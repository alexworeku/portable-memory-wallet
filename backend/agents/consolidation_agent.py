"""
Consolidation Agent — mirrors biological sleep-phase memory consolidation.

During sleep, the human brain:
  1. Replays recent episodic experiences
  2. Extracts semantic patterns from repeated episodes
  3. Transfers important short-term memories to long-term storage
  4. Prunes redundant or contradictory traces

This agent does the same for the learner's memory wallet:
  - Reviews working and short-term memories
  - Identifies patterns across related entries (e.g., three low scores → gap)
  - Creates new consolidated "insight" memories in durable buckets
  - Flags redundant entries for deprecation
  - Returns a human-readable summary of what was consolidated
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from backend.agents.base import AgentBase

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are a memory consolidation engine. Like the brain during deep sleep, you \
review a student's recent short-term and working memories and reorganize them \
into durable, structured knowledge.

MEMORY BUCKETS (reminder):
  profile / goals / progress / performance / knowledge_gaps / mastery / preferences / schedule

YOUR TASKS:
1. Identify patterns across related episodic memories (e.g., multiple low scores \
   on similar topics → a knowledge gap; multiple completed modules → mastery signal).
2. Extract semantic insights from episodic events and promote them to the \
   appropriate durable bucket (knowledge_gaps, mastery, goals).
3. Detect redundant memories that say the same thing — recommend deprecating the \
   older/weaker one.
4. Detect contradictions (e.g., mastery entry for a topic that has a recent \
   knowledge_gap entry) and flag them for resolution.
5. Optionally create new "consolidated" memory entries that synthesise multiple \
   existing ones into one coherent insight.

RULES:
- Only create new entries when there is a genuine pattern worth preserving.
- Do not create redundant entries.
- Prefer updating existing entries over creating new ones where possible.
- A consolidation run should leave the wallet more organised, not larger.

Return ONLY valid JSON — a single object with these keys:

{
  "to_create": [
    {
      "bucket":    "<bucket_name>",
      "key":       "<consolidation/unique-slug>",
      "title":     "<short label>",
      "text":      "<consolidated insight, written for LLM retrieval>",
      "tags":      ["consolidated", ...],
      "rationale": "<what pattern this captures>"
    }
  ],
  "to_update": [
    {
      "key":    "<existing_memory_key>",
      "bucket": "<bucket>",
      "title":  "<updated title>",
      "text":   "<updated text>",
      "tags":   ["..."]
    }
  ],
  "to_deprecate": ["<key1>", "<key2>"],
  "insights": "<plain-English summary of what was consolidated and why>"
}
"""


@dataclass
class ConsolidationResult:
    to_create: list[dict[str, Any]] = field(default_factory=list)
    to_update: list[dict[str, Any]] = field(default_factory=list)
    to_deprecate: list[str] = field(default_factory=list)
    insights: str = ""
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "to_create":    self.to_create,
            "to_update":    self.to_update,
            "to_deprecate": self.to_deprecate,
            "insights":     self.insights,
            "error":        self.error,
        }


class ConsolidationAgent(AgentBase):
    """
    Reviews a batch of short-term / working memories and consolidates them.

    Usage:
        agent = ConsolidationAgent()
        result = agent.consolidate(memories)
        # Apply result.to_create, result.to_update, result.to_deprecate
        # to the wallet.
    """

    def consolidate(self, memories: list[dict[str, Any]]) -> ConsolidationResult:
        """
        Consolidate a list of memory records.

        Args:
            memories: List of memory dicts from PMWWalletService.list_latest_memory()
                      or similar. Each should have: entry_id, memory_type, title,
                      plain_text, memory.consolidation_state, memory.effective_strength.

        Returns:
            ConsolidationResult with recommended create/update/deprecate actions.
        """
        if not memories:
            return ConsolidationResult(insights="No memories to consolidate.")

        memory_text = _format_memories(memories)
        prompt = (
            f"Review these {len(memories)} memories and consolidate them.\n\n"
            f"{memory_text}"
        )

        try:
            result = self._llm(prompt, system=_SYSTEM_PROMPT)
            parsed = self._parse_result(result)
            if parsed:
                return parsed
            logger.warning("ConsolidationAgent: empty LLM response")
            return ConsolidationResult(
                insights="Consolidation skipped — LLM returned no actions.",
                error="Empty LLM response",
            )
        except Exception as exc:
            logger.error("ConsolidationAgent error: %s", exc)
            return ConsolidationResult(
                insights="Consolidation failed due to an LLM error.",
                error=str(exc),
            )

    # ── Parsing ──────────────────────────────────────────────────────────────

    def _parse_result(self, llm_result: dict[str, Any]) -> ConsolidationResult | None:
        raw = self._extract_json(llm_result)
        if not isinstance(raw, dict):
            return None

        valid_buckets = {
            "profile", "goals", "progress", "performance",
            "knowledge_gaps", "mastery", "preferences", "schedule",
        }

        to_create: list[dict] = []
        for item in (raw.get("to_create") or []):
            if not isinstance(item, dict):
                continue
            if item.get("bucket") not in valid_buckets or not item.get("text"):
                continue
            to_create.append({
                "bucket": item["bucket"],
                "key":    item.get("key") or f"consolidation/{id(item)}",
                "title":  item.get("title") or "Consolidated insight",
                "text":   item["text"],
                "tags":   list(item.get("tags") or ["consolidated"]),
            })

        to_update: list[dict] = []
        for item in (raw.get("to_update") or []):
            if not isinstance(item, dict) or not item.get("key"):
                continue
            to_update.append({
                "key":    item["key"],
                "bucket": item.get("bucket", ""),
                "title":  item.get("title", ""),
                "text":   item.get("text", ""),
                "tags":   list(item.get("tags") or []),
            })

        to_deprecate = [
            str(k) for k in (raw.get("to_deprecate") or [])
            if isinstance(k, str) and k
        ]

        insights = str(raw.get("insights") or "No summary provided.")
        return ConsolidationResult(
            to_create=to_create,
            to_update=to_update,
            to_deprecate=to_deprecate,
            insights=insights,
        )


# ── Helpers ──────────────────────────────────────────────────────────────────

def _format_memories(memories: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for m in memories:
        key    = m.get("entry_id") or m.get("key") or ""
        bucket = m.get("memory_type") or ""
        title  = m.get("title") or ""
        text   = (m.get("plain_text") or m.get("short_summary") or "")[:300]
        mem    = m.get("memory") or {}
        state  = mem.get("consolidation_state") or "unknown"
        strength = mem.get("effective_strength") or 0.0
        lines.append(
            f"[{bucket}] [{state}] strength={strength:.2f} "
            f"key={key!r} title={title!r}\n  {text}"
        )
    return "\n\n".join(lines)
