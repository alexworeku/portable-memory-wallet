"""
Study Coach Agent — proactive, personalised study recommendations.

Given the learner's full memory state (buckets, health scores, decay curves),
the agent acts as an AI academic advisor and generates prioritised, actionable
study recommendations.

Unlike a chatbot that reacts to questions, the Study Coach Agent proactively
surfaces what the student should focus on right now based on:
  - Upcoming deadlines (schedule bucket, high decay rate)
  - Knowledge gaps that need reinforcement
  - Memories that are fading toward dormancy (spaced repetition trigger)
  - Mastery areas that shouldn't be over-reviewed
  - Learning preferences stored in the wallet
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from backend.agents.base import AgentBase

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are an AI academic advisor and study coach. Based on the learner's memory \
portfolio, generate prioritised, specific, actionable study recommendations.

You have access to:
  - The learner's memory buckets (what they know, their gaps, upcoming deadlines)
  - Memory health metrics (which memories are fading or dormant)
  - Their learning preferences

RECOMMENDATION PRINCIPLES:
1. Urgency first — address upcoming deadlines before anything else.
2. Weakest links — target knowledge gaps and fading memories (strength < 0.5).
3. Spaced repetition — if a memory is "at_risk" (strength 0.15–0.35), reviewing \
   it NOW prevents forgetting (Ebbinghaus effect).
4. Don't over-review mastered content — if strength > 0.8, skip it.
5. Personalise to preferences — if the learner prefers visual learning or \
   short sessions, reflect that in the recommendation.
6. Be concrete — say "Review binary search trees using the module 3 content \
   from CSE 310" not just "review data structures".

Return ONLY valid JSON — a single array. No prose, no markdown fences.

Each recommendation:
{
  "priority":         1,                // 1 = highest
  "action":           "<specific action verb + what to do>",
  "rationale":        "<why now — reference actual memory data>",
  "related_keys":     ["<memory_key>", ...],
  "bucket":           "<most relevant bucket>",
  "time_estimate":    "<e.g., 20 min>",
  "study_technique":  "<e.g., active recall, spaced repetition, worked examples>"
}
"""


@dataclass
class Recommendation:
    priority: int
    action: str
    rationale: str
    related_keys: list[str] = field(default_factory=list)
    bucket: str = "progress"
    time_estimate: str = ""
    study_technique: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "priority":        self.priority,
            "action":          self.action,
            "rationale":       self.rationale,
            "related_keys":    self.related_keys,
            "bucket":          self.bucket,
            "time_estimate":   self.time_estimate,
            "study_technique": self.study_technique,
        }


class StudyCoachAgent(AgentBase):
    """
    Generates personalised study recommendations from the learner's memory state.

    Usage:
        agent = StudyCoachAgent()
        recs = agent.recommend(memories, health_metrics)
        for r in recs:
            print(r.priority, r.action)
    """

    def recommend(
        self,
        memories: list[dict[str, Any]],
        health: dict[str, Any] | None = None,
    ) -> list[Recommendation]:
        """
        Generate study recommendations.

        Args:
            memories: All memory entries (from wallet overview / list).
            health:   Memory health metrics dict (from memory_health_score).

        Returns:
            List of Recommendation objects sorted by priority.
        """
        if not memories:
            return [Recommendation(
                priority=1,
                action="Start building your memory portfolio",
                rationale="No memories are stored yet. Add your courses, goals, and recent progress.",
                bucket="profile",
            )]

        memory_text = _format_memories_for_coach(memories)
        health_text = _format_health(health or {})

        prompt = (
            f"Generate study recommendations for this learner.\n\n"
            f"MEMORY PORTFOLIO ({len(memories)} entries):\n{memory_text}\n\n"
            f"MEMORY HEALTH:\n{health_text}"
        )

        try:
            result = self._llm(prompt, system=_SYSTEM_PROMPT)
            recs = self._parse_recommendations(result)
            if recs:
                return sorted(recs, key=lambda r: r.priority)
            logger.warning("StudyCoachAgent: empty LLM response")
        except Exception as exc:
            logger.error("StudyCoachAgent error: %s", exc)

        return _fallback_recommendations(memories)

    # ── Parsing ──────────────────────────────────────────────────────────────

    def _parse_recommendations(self, result: dict[str, Any]) -> list[Recommendation]:
        raw = self._extract_json(result)
        if not isinstance(raw, list):
            return []

        recs: list[Recommendation] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            action = item.get("action") or ""
            if not action:
                continue
            recs.append(Recommendation(
                priority=int(item.get("priority") or len(recs) + 1),
                action=action,
                rationale=str(item.get("rationale") or ""),
                related_keys=list(item.get("related_keys") or []),
                bucket=str(item.get("bucket") or "progress"),
                time_estimate=str(item.get("time_estimate") or ""),
                study_technique=str(item.get("study_technique") or ""),
            ))
        return recs


# ── Helpers ──────────────────────────────────────────────────────────────────

def _format_memories_for_coach(memories: list[dict[str, Any]]) -> str:
    """Format memories into a compact prompt string, prioritising at-risk ones."""
    # Sort: at-risk first, then by bucket
    def sort_key(m: dict) -> tuple:
        mem = m.get("memory") or {}
        strength = float(mem.get("effective_strength") or 1.0)
        state = mem.get("consolidation_state") or ""
        return (0 if state == "dormant" else 1 if strength < 0.35 else 2, strength)

    sorted_mems = sorted(memories, key=sort_key)
    lines: list[str] = []
    for m in sorted_mems[:20]:  # cap to 20 for prompt size
        key      = m.get("entry_id") or m.get("key") or ""
        bucket   = m.get("memory_type") or ""
        title    = m.get("title") or ""
        text     = (m.get("plain_text") or "")[:200]
        mem      = m.get("memory") or {}
        strength = float(mem.get("effective_strength") or 1.0)
        state    = mem.get("consolidation_state") or ""
        dormant  = mem.get("days_until_dormant")
        dormant_str = f" | dormant in {dormant:.1f}d" if dormant is not None else ""
        lines.append(
            f"[{bucket}] [{state}] str={strength:.2f}{dormant_str} "
            f"key={key!r}\n  {title}: {text}"
        )
    return "\n\n".join(lines)


def _format_health(health: dict[str, Any]) -> str:
    if not health:
        return "(no health data)"
    return (
        f"Overall score: {health.get('overall_score', 0):.1f}% | "
        f"Total: {health.get('total', 0)} | "
        f"Strong: {health.get('strong', 0)} | "
        f"Moderate: {health.get('moderate', 0)} | "
        f"Fading: {health.get('fading', 0)} | "
        f"Weak: {health.get('weak', 0)} | "
        f"Dormant: {health.get('dormant', 0)} | "
        f"At-risk: {health.get('at_risk', 0)}"
    )


def _fallback_recommendations(memories: list[dict[str, Any]]) -> list[Recommendation]:
    """Minimal recommendations when the LLM is unavailable."""
    recs: list[Recommendation] = []
    for m in memories:
        mem = m.get("memory") or {}
        strength = float(mem.get("effective_strength") or 1.0)
        if strength < 0.35:
            recs.append(Recommendation(
                priority=1,
                action=f"Review: {m.get('title') or 'memory entry'}",
                rationale=f"Memory strength is {strength:.2f} — approaching dormancy.",
                related_keys=[m.get("entry_id") or ""],
                bucket=m.get("memory_type") or "progress",
            ))
    return recs[:5] or [Recommendation(
        priority=1,
        action="Review your memory portfolio",
        rationale="All memories appear healthy.",
        bucket="progress",
    )]
