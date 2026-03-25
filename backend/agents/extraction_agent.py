"""
ExtractionAgent — reads source content and produces signal objects, then
pushes them to the signal_queue table for downstream curation.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from backend import db
from backend.agents.base import AgentBase

logger = logging.getLogger(__name__)

_VALID_SIGNAL_TYPES = {
    "mastery", "gap", "preference", "behavior",
    "fact", "goal", "feedback", "observation",
}
_VALID_DURABILITIES = {"fixed", "persistent", "long", "medium", "short"}
_VALID_DOMAINS = {"academic", "career", "profile", "goals"}

_EXTRACTION_SYSTEM = """
You are a selective learner memory agent. Your job is to read a chat exchange and
extract only signals that are genuinely worth storing for future personalization.

Be conservative. Most chat turns should produce 0-2 signals. Only save something if it
would meaningfully change how an AI assistant should interact with this person in a
FUTURE conversation.

ONLY extract a signal when the USER explicitly or clearly reveals:
- A learning goal or intention ("I want to pass X", "I'm trying to improve at Y")
- A confirmed knowledge gap or confusion ("I don't understand Z", "I keep getting X wrong")
- A confirmed area of mastery ("I already know X well", confirmed by context)
- A stable personal fact or background (major, degree program, career goal)
- A strong learning preference or working style
- A specific frustration or struggle that is likely to persist

DO NOT extract signals for:
- Greetings, small talk, or generic questions
- Anything the ASSISTANT says (only the user's own words reveal facts about the user)
- Temporary, context-specific requests ("what's due this week?")
- Anything the AI can infer from a normal conversation without needing to remember
- Vague or unsupported observations (confidence below 0.6)

Signal schema:
{
  "signal_type": one of: mastery | gap | preference | fact | goal,
  "subject": {
    "topic": "<specific topic, skill, or concept — be precise>",
    "course_ref": "<course name or null>",
    "domain": one of: academic | career | profile | goals
  },
  "content": "<a clear, reusable statement about this learner, written as if briefing a future AI session>",
  "evidence": "<exact quote from the user message that supports this, or null>",
  "confidence": <float 0.6 to 1.0 — do not include signals below 0.6>,
  "durability": one of: persistent | long | medium,
  "source": "chat_session"
}

Return ONLY a valid JSON array. Return [] if nothing is worth saving.
Fewer, higher-quality signals are always better than many weak ones.
"""

# Minimum confidence to persist a chat-extracted signal
_MIN_CHAT_CONFIDENCE = 0.6
# Maximum signals to store from a single chat exchange
_MAX_CHAT_SIGNALS = 4


class ExtractionAgent(AgentBase):
    """
    Triggered by new source events. Reads source content and produces signal
    objects. Does NOT write to memory_records directly — pushes to signal_queue.
    """

    def extract_from_source(
        self,
        source_event: str,
        source_content: str,
        source_metadata: dict,
    ) -> list[dict]:
        """
        Call the LLM to extract signals from source_content.

        Returns a list of validated signal dicts. Invalid signals are skipped.
        """
        context_hint = ""
        if source_metadata:
            context_hint = f"\n\nSource context: {json.dumps(source_metadata, ensure_ascii=False)[:500]}"

        prompt = (
            f"Source event: {source_event}\n"
            f"Content to analyze:\n\n{source_content[:6000]}"
            f"{context_hint}"
        )

        raw_text = self._llm(prompt, system=_EXTRACTION_SYSTEM)
        if not raw_text:
            logger.warning("ExtractionAgent._llm returned empty for event=%s", source_event)
            return []

        parsed = self._extract_json(raw_text)
        if not isinstance(parsed, list):
            logger.warning(
                "ExtractionAgent: LLM did not return a JSON array for event=%s, got: %.200s",
                source_event,
                raw_text,
            )
            return []

        signals: list[dict] = []
        for item in parsed:
            validated = self._validate_signal(item, source_event)
            if validated is not None:
                signals.append(validated)

        # For chat sessions: enforce confidence floor and signal cap
        if source_event == "chat_session":
            signals = [s for s in signals if s["confidence"] >= _MIN_CHAT_CONFIDENCE]
            # Sort by confidence descending and keep only the most valuable
            signals.sort(key=lambda s: s["confidence"], reverse=True)
            signals = signals[:_MAX_CHAT_SIGNALS]

        return signals

    def _validate_signal(self, item: Any, source_event: str) -> dict | None:
        """
        Validate a signal dict returned by the LLM.
        Returns the cleaned dict, or None if required fields are missing/invalid.
        """
        if not isinstance(item, dict):
            return None

        signal_type = str(item.get("signal_type", "")).strip()
        if signal_type not in _VALID_SIGNAL_TYPES:
            logger.debug("Skipping signal with invalid signal_type=%r", signal_type)
            return None

        subject = item.get("subject")
        if not isinstance(subject, dict):
            return None
        topic = str(subject.get("topic", "")).strip()
        if not topic:
            return None
        domain = str(subject.get("domain", "academic")).strip()
        if domain not in _VALID_DOMAINS:
            domain = "academic"

        content = str(item.get("content", "")).strip()
        if not content:
            return None

        durability = str(item.get("durability", "medium")).strip()
        if durability not in _VALID_DURABILITIES:
            durability = "medium"

        try:
            confidence = float(item.get("confidence", 0.5))
            confidence = max(0.0, min(1.0, confidence))
        except (TypeError, ValueError):
            confidence = 0.5

        source = str(item.get("source", source_event)).strip() or source_event
        evidence = item.get("evidence")
        evidence = str(evidence).strip() if evidence else None

        return {
            "signal_type": signal_type,
            "subject": {
                "topic": topic,
                "course_ref": str(subject.get("course_ref", "")).strip() or None,
                "domain": domain,
            },
            "content": content,
            "evidence": evidence,
            "confidence": confidence,
            "durability": durability,
            "source": source,
        }

    # ── Queue helpers ────────────────────────────────────────────────────────

    def queue_from_canvas_sync(self, canvas_data: dict) -> int:
        """
        Serialize canvas_data and INSERT one row into signal_queue.
        Returns the count of queued items (always 1 on success).
        """
        source_content = json.dumps(canvas_data, ensure_ascii=False, default=str)
        source_metadata: dict[str, Any] = {
            "sync_type": "canvas_sync",
            "course_count": len(canvas_data.get("courses", [])),
        }
        db.execute(
            """
            INSERT INTO signal_queue (learner_id, source_event, source_content, source_metadata)
            VALUES (%s, %s, %s, %s)
            """,
            (
                self.learner_id,
                "canvas_sync",
                source_content,
                json.dumps(source_metadata),
            ),
        )
        return 1

    def queue_from_chat(
        self,
        user_message: str,
        assistant_response: str,
        session_id: str | None = None,
    ) -> int:
        """
        Queue a chat exchange for signal extraction.
        Returns the count of queued items (always 1 on success).
        """
        source_content = json.dumps(
            {
                "user_message": user_message,
                "assistant_response": assistant_response,
            },
            ensure_ascii=False,
        )
        source_metadata: dict[str, Any] = {"session_id": session_id or ""}
        db.execute(
            """
            INSERT INTO signal_queue (learner_id, source_event, source_content, source_metadata)
            VALUES (%s, %s, %s, %s)
            """,
            (
                self.learner_id,
                "chat_session",
                source_content,
                json.dumps(source_metadata),
            ),
        )
        return 1

    def process_queue(self) -> int:
        """
        Fetch up to 10 pending items from signal_queue, extract signals from
        each, push results to memory_records via MemoryCuratorAgent, and mark
        each item done or failed.

        Returns the count of items successfully processed.
        """
        # Import here to avoid circular dependency
        from backend.agents.curator_agent import MemoryCuratorAgent

        rows = db.query(
            """
            SELECT id, source_event, source_content, source_metadata
            FROM signal_queue
            WHERE learner_id = %s AND status = 'pending'
            ORDER BY created_at ASC
            LIMIT 10
            """,
            (self.learner_id,),
        )

        curator = MemoryCuratorAgent(self.learner_id)
        processed = 0

        for row in rows:
            queue_id = row["id"]
            try:
                metadata = row["source_metadata"] or {}
                if isinstance(metadata, str):
                    metadata = json.loads(metadata)

                signals = self.extract_from_source(
                    source_event=row["source_event"],
                    source_content=row["source_content"],
                    source_metadata=metadata,
                )

                if signals:
                    curator.curate(signals)

                db.execute(
                    """
                    UPDATE signal_queue
                    SET status = 'done', processed_at = now()
                    WHERE id = %s
                    """,
                    (queue_id,),
                )
                processed += 1

            except Exception as exc:
                logger.error("process_queue failed for queue_id=%s: %s", queue_id, exc)
                db.execute(
                    """
                    UPDATE signal_queue
                    SET status = 'failed', processed_at = now()
                    WHERE id = %s
                    """,
                    (queue_id,),
                )

        return processed
