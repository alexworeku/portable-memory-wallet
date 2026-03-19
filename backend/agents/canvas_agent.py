"""
Canvas Agent — LLM-powered Canvas data extraction and memory routing.

Replaces the hard-coded CanvasBucketMapper with an agent that reasons
holistically about a student's Canvas data to produce richer, more
context-aware memory entries.

The agent understands nuance the rules cannot:
  - A 75% in a graduate algorithms course may indicate mastery
  - An announcement mentioning "office hours cancelled" belongs in schedule
  - A completed module on "Recursion" implies progress AND mastery signal
  - Repeated low scores across multiple assignments reveal a pattern, not just a gap

Falls back to the rules-based CanvasBucketMapper if the LLM fails.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from backend.agents.base import AgentBase
from backend.canvas_pipeline import CanvasBucketMapper, MemoryEntry, SyncResult

logger = logging.getLogger(__name__)

# How many characters of Canvas data to send per LLM call (safety limit)
_MAX_PAYLOAD_CHARS = 12_000

_SYSTEM_PROMPT = """\
You are a learning memory specialist analyzing Canvas LMS data for a student.

Your goal: extract meaningful insights from raw Canvas data and organize them \
into the student's memory wallet. Think like a thoughtful academic advisor — \
not a rigid rule engine.

MEMORY BUCKETS (what belongs in each):
  profile        — enrollment facts, course info, institutional identity
  goals          — learning objectives inferred from course structure or trajectory
  progress       — active work, module/assignment completion, what is in-flight
  performance    — grades, scores, assessment results (episodic — fades over time)
  knowledge_gaps — specific topics the student struggles with; be precise
  mastery        — specific concepts/skills the student has demonstrated proficiency in
  preferences    — inferred learning habits or style preferences
  schedule       — deadlines, exams, time-sensitive events (fades fast after due date)

REASONING GUIDELINES:
1. Score context matters. A 78% in a graduate-level course may indicate mastery; \
   78% in an easy intro course may be a gap. When unsure, use performance.
2. Read announcement content. "Midterm postponed to Friday" → schedule. \
   "Here is a helpful recursion guide" → progress or goals.
3. Completed modules imply mastery of that module's topic — extract the concept name.
4. Write memory text as if briefing the student's AI tutor. Include context, \
   not just raw facts. Good: "Struggling with binary search trees: scored 52% \
   on Assignment 3 in CSE 310." Bad: "Low score on Assignment 3."
5. One Canvas entity can produce entries in multiple buckets.
6. Omit entries that would be empty, trivially obvious, or redundant.
7. Be specific in titles and text — name the course, concept, and score.

Return ONLY valid JSON — a single array of entry objects. No prose before or after.

Each entry must have these fields:
{
  "bucket":    "<one of the 8 bucket names>",
  "key":       "<canvas/type/id[/subtype]>",
  "title":     "<short label, ≤ 60 chars>",
  "text":      "<rich, context-aware memory text>",
  "tags":      ["<tag>", ...],
  "rationale": "<one sentence: why this bucket>"
}
"""


@dataclass
class AgentSyncResult:
    """Extended SyncResult that also tracks LLM call stats."""
    base: SyncResult = field(default_factory=SyncResult)
    llm_calls: int = 0
    llm_fallbacks: int = 0  # courses that fell back to rules-based mapper

    def to_dict(self) -> dict[str, Any]:
        d = self.base.to_dict()
        d["agent"] = {
            "llm_calls": self.llm_calls,
            "llm_fallbacks": self.llm_fallbacks,
        }
        return d


class CanvasAgent(AgentBase):
    """
    LLM-backed Canvas sync agent.

    Usage:
        agent = CanvasAgent()
        result = agent.sync(adapter, wallet_service, course_ids=None)
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._fallback_mapper = CanvasBucketMapper()

    # ── Public entry point ───────────────────────────────────────────────────

    def sync(
        self,
        adapter: Any,
        wallet_service: Any,
        course_ids: list[str] | None = None,
    ) -> AgentSyncResult:
        """Run the full Extract → Agent-Transform → Load pipeline."""
        agent_result = AgentSyncResult()
        result = agent_result.base

        # Phase 1 — Extract (same as rules-based pipeline)
        from backend.canvas_pipeline import CanvasPipeline
        pipeline = CanvasPipeline(adapter, wallet_service)
        raw = pipeline._extract(course_ids, result)
        if not result.course_ids:
            return agent_result

        # Phase 2 — Agent Transform (per-course LLM calls)
        all_entries: list[MemoryEntry] = []
        for course in raw["courses"]:
            cid = str(course.get("id", ""))
            if cid not in result.course_ids:
                continue
            entries = self._agent_transform_course(cid, course, raw, agent_result)
            all_entries.extend(entries)

        # Phase 3 — Load (same bulk upsert as rules-based pipeline)
        pipeline._load(all_entries, result)
        return agent_result

    # ── Per-course agent transform ───────────────────────────────────────────

    def _agent_transform_course(
        self,
        cid: str,
        course: dict[str, Any],
        raw: dict[str, Any],
        agent_result: AgentSyncResult,
    ) -> list[MemoryEntry]:
        """Call the LLM to transform one course's data into MemoryEntry objects."""
        payload = self._build_payload(cid, course, raw)
        prompt = (
            f"Here is the Canvas data for one course. "
            f"Extract memory entries as instructed.\n\n"
            f"```json\n{json.dumps(payload, indent=2)[:_MAX_PAYLOAD_CHARS]}\n```"
        )

        try:
            llm_result = self._llm(prompt, system=_SYSTEM_PROMPT)
            agent_result.llm_calls += 1
            entries = self._parse_entries(llm_result)
            if entries:
                return entries
            # LLM returned nothing useful — fall back
            logger.warning("CanvasAgent: empty LLM response for course %s, falling back", cid)
        except Exception as exc:
            logger.warning("CanvasAgent: LLM error for course %s: %s — falling back", cid, exc)

        agent_result.llm_fallbacks += 1
        return self._fallback(cid, course, raw)

    # ── Payload construction ─────────────────────────────────────────────────

    def _build_payload(
        self,
        cid: str,
        course: dict[str, Any],
        raw: dict[str, Any],
    ) -> dict[str, Any]:
        """Build a structured summary of one course's Canvas data for the LLM."""
        cname = course.get("name") or course.get("course_code") or f"Course {cid}"
        return {
            "course": {
                "id": cid,
                "name": cname,
                "code": course.get("course_code"),
                "term": (course.get("term") or {}).get("name"),
                "state": course.get("workflow_state"),
            },
            "enrollments": [
                _slim_enrollment(e)
                for e in raw["enrollments"].get(cid, [])
            ],
            "modules": [
                _slim_module(m)
                for m in raw["modules"].get(cid, [])
            ],
            "assignments": [
                _slim_assignment(a)
                for a in raw["assignments"].get(cid, [])
            ],
            "quizzes": [
                _slim_quiz(q)
                for q in raw["quizzes"].get(cid, [])
            ],
            "announcements": [
                _slim_announcement(a)
                for a in raw["announcements"].get(cid, [])
            ],
        }

    # ── Entry parsing ────────────────────────────────────────────────────────

    def _parse_entries(self, llm_result: dict[str, Any]) -> list[MemoryEntry]:
        """Parse LLM JSON response into MemoryEntry objects."""
        raw_list = self._extract_json(llm_result)
        if not isinstance(raw_list, list):
            return []

        valid_buckets = {
            "profile", "goals", "progress", "performance",
            "knowledge_gaps", "mastery", "preferences", "schedule",
        }
        entries: list[MemoryEntry] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            bucket = item.get("bucket", "")
            key = item.get("key", "")
            title = item.get("title", "")
            text = item.get("text", "")
            if not bucket or bucket not in valid_buckets or not key or not text:
                continue
            entries.append(MemoryEntry(
                bucket=bucket,
                key=key,
                title=title or key,
                text=text,
                tags=list(item.get("tags") or []),
                source="canvas-agent",
            ))
        return entries

    # ── Fallback ─────────────────────────────────────────────────────────────

    def _fallback(
        self,
        cid: str,
        course: dict[str, Any],
        raw: dict[str, Any],
    ) -> list[MemoryEntry]:
        """Rules-based fallback for one course when the LLM fails."""
        cname = course.get("name") or course.get("course_code") or f"Course {cid}"
        entries: list[MemoryEntry] = []
        entries.extend(self._fallback_mapper.map_course(course))
        for e in raw["enrollments"].get(cid, []):
            entries.extend(self._fallback_mapper.map_enrollment(e, cname))
        for s in raw["sections"].get(cid, []):
            entries.extend(self._fallback_mapper.map_section(s, cname))
        for m in raw["modules"].get(cid, []):
            entries.extend(self._fallback_mapper.map_module(m, cname))
        for a in raw["assignments"].get(cid, []):
            entries.extend(self._fallback_mapper.map_assignment(a, cname))
        for q in raw["quizzes"].get(cid, []):
            entries.extend(self._fallback_mapper.map_quiz(q, cname))
        for a in raw["announcements"].get(cid, []):
            entries.extend(self._fallback_mapper.map_announcement(a, cname))
        for p in raw["pages"].get(cid, []):
            entries.extend(self._fallback_mapper.map_page(p, cname))
        return entries


# ── Canvas data slimming helpers ─────────────────────────────────────────────
# These strip fields that are noisy for the LLM but preserve what matters.

def _slim_enrollment(e: dict) -> dict:
    grades = e.get("grades") or {}
    return {
        "id": e.get("id"),
        "state": e.get("enrollment_state"),
        "current_score": grades.get("current_score"),
        "final_score": grades.get("final_score"),
        "grade": grades.get("current_grade") or grades.get("final_grade"),
    }


def _slim_module(m: dict) -> dict:
    items = m.get("items") or []
    return {
        "id": m.get("id"),
        "name": m.get("name"),
        "state": m.get("state"),
        "items_count": m.get("items_count"),
        "completed_at": m.get("completed_at"),
        "item_titles": [i.get("title") for i in items[:8] if i.get("title")],
    }


def _slim_assignment(a: dict) -> dict:
    sub = a.get("submission") or {}
    return {
        "id": a.get("id"),
        "name": a.get("name"),
        "due_at": a.get("due_at"),
        "points_possible": a.get("points_possible"),
        "score": sub.get("score"),
        "grade": sub.get("grade"),
        "submitted_at": sub.get("submitted_at"),
        "state": sub.get("workflow_state"),
        "description_snippet": (a.get("description") or "")[:200],
    }


def _slim_quiz(q: dict) -> dict:
    return {
        "id": q.get("id"),
        "title": q.get("title"),
        "due_at": q.get("due_at"),
        "points_possible": q.get("points_possible"),
        "question_count": q.get("question_count"),
        "quiz_type": q.get("quiz_type"),
    }


def _slim_announcement(a: dict) -> dict:
    from backend.canvas_pipeline import _strip_html
    return {
        "id": a.get("id"),
        "title": a.get("title"),
        "posted_at": a.get("posted_at"),
        "message": _strip_html(a.get("message") or "")[:400],
    }
