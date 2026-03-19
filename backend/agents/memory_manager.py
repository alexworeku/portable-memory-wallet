"""
Memory Manager Agent — routes free-form information into the right memory bucket(s).

Acts like a personal assistant who decides how to file away new information.
Given unstructured text (from chat, voice, user notes, external events), the
agent decides:

  1. Which bucket(s) this information belongs to
  2. Whether to create a new memory or update an existing one
  3. How to structure the text for maximum clarity when later retrieved by an LLM
  4. What tags to apply

Replaces the simple bucket param in save_learner_memory with intelligent routing.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from backend.agents.base import AgentBase

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are a personal memory assistant for a learner. Your job is to decide how \
to store new information in their memory wallet.

MEMORY BUCKETS:
  profile        — who the learner is: program, institution, year, background
  goals          — learning objectives, target skills, career goals
  progress       — what they are actively working on; course/module completion
  performance    — grades, quiz scores, test results, assessment outcomes
  knowledge_gaps — topics they struggle with, misconceptions, areas needing work
  mastery        — concepts/skills they have clearly demonstrated proficiency in
  preferences    — how they like to learn: style, format, pacing, tone
  schedule       — deadlines, exam dates, appointments, time-sensitive reminders

DECISION PROCESS:
1. Identify the core fact, event, or insight in the input text.
2. Choose the bucket(s) that best capture its nature.
3. Check the current memory snapshot — is there an existing memory to UPDATE \
   rather than creating a duplicate?
4. Rewrite the text for maximum LLM readability: be specific, include context, \
   avoid pronouns without antecedents.
5. Pick descriptive tags.

RULES:
- Prefer updating an existing memory over creating a redundant new one.
- A single input can produce multiple operations in different buckets if warranted.
- If the input is too vague to classify, use the progress bucket and note it needs refinement.
- Never lose information — if unsure of bucket, choose the most likely one.

Return ONLY a valid JSON array — no prose, no markdown fences.

Each operation:
{
  "operation": "create" | "update",
  "bucket":    "<bucket_name>",
  "key":       "<existing_key>",    // required only for "update"
  "title":     "<short label, ≤ 60 chars>",
  "text":      "<well-structured memory text optimised for LLM retrieval>",
  "tags":      ["<tag>", ...],
  "rationale": "<one sentence: why this routing decision>"
}
"""


@dataclass
class RoutingDecision:
    operation: str        # "create" | "update"
    bucket: str
    title: str
    text: str
    tags: list[str] = field(default_factory=list)
    key: str | None = None       # existing key, for updates
    rationale: str = ""

    def as_store_kwargs(self) -> dict[str, Any]:
        """Convert to kwargs for PMWWalletService.put_text_object / update calls."""
        return {
            "bucket": self.bucket,
            "text": self.text,
            "title": self.title,
            "tags": self.tags,
        }


class MemoryManagerAgent(AgentBase):
    """
    Routes unstructured text into the learner's memory wallet.

    Usage:
        agent = MemoryManagerAgent()
        decisions = agent.classify(text, memory_snapshot)
        for d in decisions:
            if d.operation == "create":
                wallet.put_text_object(**d.as_store_kwargs(), source="memory-manager")
            else:
                wallet.update_object(d.key, **d.as_store_kwargs())
    """

    def classify(
        self,
        text: str,
        memory_snapshot: dict[str, Any] | None = None,
    ) -> list[RoutingDecision]:
        """
        Classify and route a piece of text into one or more memory buckets.

        Args:
            text:            The unstructured input to classify.
            memory_snapshot: Current memory state (from wallet.fetch_context),
                             used by the agent to detect updates vs. new entries.

        Returns:
            List of RoutingDecision objects.  Falls back to a single progress
            entry if the LLM fails.
        """
        snapshot_summary = _format_snapshot(memory_snapshot or {})
        prompt = (
            f"New information to file in the learner's memory wallet:\n\n"
            f"\"{text}\"\n\n"
            f"Current memory snapshot (for detecting existing entries to update):\n"
            f"{snapshot_summary}"
        )

        try:
            result = self._llm(prompt, system=_SYSTEM_PROMPT)
            decisions = self._parse_decisions(result)
            if decisions:
                return decisions
            logger.warning("MemoryManagerAgent: empty LLM response, falling back")
        except Exception as exc:
            logger.warning("MemoryManagerAgent: LLM error: %s — falling back", exc)

        return _fallback_decision(text)

    # ── Parsing ──────────────────────────────────────────────────────────────

    def _parse_decisions(self, result: dict[str, Any]) -> list[RoutingDecision]:
        raw = self._extract_json(result)
        if not isinstance(raw, list):
            return []

        valid_buckets = {
            "profile", "goals", "progress", "performance",
            "knowledge_gaps", "mastery", "preferences", "schedule",
        }
        decisions: list[RoutingDecision] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            bucket = item.get("bucket", "")
            text = item.get("text", "")
            operation = item.get("operation", "create")
            if not bucket or bucket not in valid_buckets or not text:
                continue
            decisions.append(RoutingDecision(
                operation=operation if operation in ("create", "update") else "create",
                bucket=bucket,
                title=str(item.get("title") or "")[:60],
                text=text,
                tags=list(item.get("tags") or []),
                key=item.get("key") or None,
                rationale=str(item.get("rationale") or ""),
            ))
        return decisions


# ── Helpers ──────────────────────────────────────────────────────────────────

def _format_snapshot(snapshot: dict[str, Any]) -> str:
    """Produce a compact text summary of recent memories for the LLM prompt."""
    lines: list[str] = []
    # snapshot from fetch_context: keys are bucket names, values are memory dicts
    relevant = snapshot.get("relevant_memories") or []
    bucket_snap = snapshot.get("snapshot") or {}

    all_mems: list[dict] = list(relevant)
    for v in bucket_snap.values():
        if isinstance(v, dict):
            all_mems.append(v)

    if not all_mems:
        return "(no memories stored yet)"

    for m in all_mems[:15]:
        key = m.get("entry_id") or m.get("key") or ""
        bucket = m.get("memory_type") or ""
        title = m.get("title") or ""
        text = (m.get("plain_text") or m.get("short_summary") or "")[:150]
        lines.append(f"[{bucket}] key={key!r} title={title!r}: {text}")

    return "\n".join(lines) or "(no memories stored yet)"


def _fallback_decision(text: str) -> list[RoutingDecision]:
    """Minimal fallback when the LLM is unavailable."""
    return [RoutingDecision(
        operation="create",
        bucket="progress",
        title=text[:60],
        text=text,
        tags=["unclassified"],
        rationale="LLM unavailable — filed in progress as fallback",
    )]
