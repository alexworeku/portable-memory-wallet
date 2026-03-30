"""
MemoryAuditor — nightly processor that applies confidence decay, resolves gaps,
and detects contradictions in memory_records.
"""
from __future__ import annotations

import logging
from typing import Any

from backend import db
from backend.pipeline.base import LLMBase

logger = logging.getLogger(__name__)

# Fractional daily decay rates per durability tier
_DECAY_RATES: dict[str, float] = {
    "short": 0.15,
    "medium": 0.05,
    "long": 0.02,
    "persistent": 0.005,
    "fixed": 0.0,
}
_MIN_CONFIDENCE = 0.1


class MemoryAuditor(LLMBase):
    """
    Nightly processor — applies decay, resolves gaps, and flags contradictions.
    All operations are scoped to self.learner_id.
    """

    def run_audit(self) -> dict[str, Any]:
        """
        Run the full audit pipeline:
          1. Apply confidence decay to active records
          2. Resolve gap signals superseded by mastery
          3. Detect mastery/gap contradictions

        Returns a summary dict with counts for each stage.
        """
        decayed_count = self._apply_decay()
        resolved_count = self._resolve_gaps()
        flagged_count = self._detect_contradictions()

        summary = {
            "learner_id": self.learner_id,
            "decayed": decayed_count,
            "gaps_resolved": resolved_count,
            "contradictions_flagged": flagged_count,
        }
        logger.info("MemoryAuditor run_audit: %s", summary)
        return summary

    def _apply_decay(self) -> int:
        """
        Reduce confidence on all active records according to their durability.

        Decay formula: new_confidence = confidence * (1 - decay_rate)

        Records whose new_confidence drops below _MIN_CONFIDENCE are marked
        status='decayed'. All other active records get their confidence updated.

        Returns the total count of records updated (decayed + confidence-reduced).
        """
        active_records = db.query(
            """
            SELECT id, confidence, durability
            FROM memory_records
            WHERE learner_id = %s
              AND status = 'active'
              AND durability != 'fixed'
            """,
            (self.learner_id,),
        )

        updated = 0

        for row in active_records:
            record_id = row["id"]
            confidence = float(row["confidence"])
            durability = str(row["durability"])
            decay_rate = _DECAY_RATES.get(durability, _DECAY_RATES["medium"])

            if decay_rate == 0.0:
                continue

            new_confidence = confidence * (1.0 - decay_rate)

            if new_confidence < _MIN_CONFIDENCE:
                db.execute(
                    """
                    UPDATE memory_records
                    SET status = 'decayed',
                        confidence = %s,
                        decayed_at = now(),
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (new_confidence, record_id),
                )
            else:
                db.execute(
                    """
                    UPDATE memory_records
                    SET confidence = %s,
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (new_confidence, record_id),
                )

            updated += 1

        return updated

    def _resolve_gaps(self) -> int:
        """
        Find gap signals that are superseded by a mastery signal on the same
        topic with higher confidence.

        Marks resolved gaps as status='superseded'.

        Returns the count of gaps resolved.
        """
        # Fetch all active gap records for this learner
        gaps = db.query(
            """
            SELECT id, subject->>'topic' AS topic, confidence
            FROM memory_records
            WHERE learner_id = %s
              AND signal_type = 'gap'
              AND status = 'active'
            """,
            (self.learner_id,),
        )

        resolved = 0

        for gap in gaps:
            gap_topic = str(gap["topic"] or "").strip()
            gap_confidence = float(gap["confidence"])

            if not gap_topic:
                continue

            # Look for a mastery record on the same topic with higher confidence
            mastery = db.query_one(
                """
                SELECT id, confidence
                FROM memory_records
                WHERE learner_id = %s
                  AND signal_type = 'mastery'
                  AND status = 'active'
                  AND subject->>'topic' ILIKE %s
                  AND confidence > %s
                ORDER BY confidence DESC
                LIMIT 1
                """,
                (self.learner_id, f"%{gap_topic}%", gap_confidence),
            )

            if mastery:
                db.execute(
                    """
                    UPDATE memory_records
                    SET status = 'superseded', updated_at = now()
                    WHERE id = %s
                    """,
                    (gap["id"],),
                )
                resolved += 1

        return resolved

    def _detect_contradictions(self) -> int:
        """
        Find topics where both mastery (confidence > 0.7) and gap
        (confidence > 0.7) coexist as active records. Mark both as
        status='flagged' for human review.

        Returns the count of individual records flagged (pairs * 2).
        """
        # Fetch high-confidence mastery records
        mastery_records = db.query(
            """
            SELECT id, subject->>'topic' AS topic, confidence
            FROM memory_records
            WHERE learner_id = %s
              AND signal_type = 'mastery'
              AND status = 'active'
              AND confidence > 0.7
            """,
            (self.learner_id,),
        )

        flagged = 0

        for mastery in mastery_records:
            topic = str(mastery["topic"] or "").strip()
            if not topic:
                continue

            # Look for a high-confidence gap on the same topic
            conflicting_gaps = db.query(
                """
                SELECT id
                FROM memory_records
                WHERE learner_id = %s
                  AND signal_type = 'gap'
                  AND status = 'active'
                  AND confidence > 0.7
                  AND subject->>'topic' ILIKE %s
                """,
                (self.learner_id, f"%{topic}%"),
            )

            if conflicting_gaps:
                # Flag the mastery record
                db.execute(
                    """
                    UPDATE memory_records
                    SET status = 'flagged', updated_at = now()
                    WHERE id = %s
                    """,
                    (mastery["id"],),
                )
                flagged += 1

                # Flag each conflicting gap record
                for gap in conflicting_gaps:
                    db.execute(
                        """
                        UPDATE memory_records
                        SET status = 'flagged', updated_at = now()
                        WHERE id = %s
                        """,
                        (gap["id"],),
                    )
                    flagged += 1

        return flagged
