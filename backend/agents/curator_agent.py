"""
MemoryCurator — processes extracted signals and decides whether to
supersede, merge, append, or discard each one against existing memory records.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from backend import db
from backend.pipeline.base import LLMBase
from backend.services.embeddings import get_embedding

logger = logging.getLogger(__name__)

# Source reliability weights used for weighted confidence averaging
_SOURCE_WEIGHTS: dict[str, float] = {
    "canvas": 1.0,
    "instructor_feedback": 1.0,
    "quiz_result": 0.9,
    "canvas_sync": 0.85,
    "interaction_agent": 0.7,
    "external_agent": 0.65,
    "manual": 0.6,
}
_DEFAULT_SOURCE_WEIGHT = 0.65

# Signal types that directly contradict each other on the same topic
_CONTRADICTIONS: dict[str, str] = {
    "mastery": "gap",
    "gap":     "mastery",
}


def _topics_related(a: str, b: str) -> bool:
    """
    True if topics share enough meaningful words to be about the same concept.
    Uses bidirectional word-overlap: checks both a⊆b and b⊆a directions.
    """
    stops = {"a","an","the","in","of","for","and","or","with","on","at","to",
              "my","i","is","are","was","were","it","this","that","how","why"}
    words_a = {w for w in a.lower().split() if w not in stops and len(w) > 2}
    words_b = {w for w in b.lower().split() if w not in stops and len(w) > 2}
    if not words_a or not words_b:
        return False
    overlap = len(words_a & words_b)
    # At least half the smaller set must overlap
    return overlap / min(len(words_a), len(words_b)) >= 0.5


class MemoryCurator(LLMBase):
    """
    Processes signals and decides: supersede | merge | append | discard.
    Writes final decisions to memory_records.
    """

    def curate(self, signals: list[dict]) -> dict[str, int]:
        """
        Process a list of signal dicts and persist them to memory_records.

        Decision logic per signal:
        - No existing active record for same learner+topic → append (INSERT)
        - Existing record has lower confidence, same topic → supersede
          (UPDATE existing to status='superseded', INSERT new)
        - Existing record is compatible (different evidence, same topic,
          similar confidence) → merge (UPDATE content + weighted confidence)
        - Existing record is stronger (higher confidence, same signal_type)
          → discard
        - Contradicting signal_type (mastery vs gap) on same topic → always
          supersede the old one regardless of confidence

        Returns counts: {superseded, merged, appended, discarded}
        """
        counts: dict[str, int] = {
            "superseded": 0,
            "merged": 0,
            "appended": 0,
            "discarded": 0,
        }

        for signal in signals:
            try:
                # Hard gate: never persist weak signals
                if float(signal.get("confidence", 0)) < 0.55:
                    counts["discarded"] += 1
                    continue
                action = self._decide_and_apply(signal)
                counts[action] += 1
            except Exception as exc:
                logger.error("MemoryCurator.curate error for signal=%r: %s", signal, exc)

        return counts

    def _decide_and_apply(self, signal: dict) -> str:
        """
        Determine the correct curation action for one signal and apply it.
        Returns the action taken: 'appended', 'superseded', 'merged', or 'discarded'.
        """
        subject = signal.get("subject") or {}
        topic = str(subject.get("topic", "")).strip()
        signal_type = signal.get("signal_type", "")
        new_confidence = float(signal.get("confidence", 0.5))
        new_source = str(signal.get("source", "manual"))

        # Broad fetch: records where existing topic contains new topic keywords,
        # or new topic contains existing topic keywords (bidirectional)
        keywords = [w for w in topic.split() if len(w) > 3]
        if keywords:
            like_clauses = " OR ".join(["subject->>'topic' ILIKE %s"] * len(keywords))
            params = [self.learner_id] + [f"%{k}%" for k in keywords]
            candidates = db.query(
                f"""
                SELECT id, signal_type, content, evidence, confidence, source, durability,
                       subject->>'topic' AS topic
                FROM memory_records
                WHERE learner_id = %s
                  AND status = 'active'
                  AND ({like_clauses})
                ORDER BY confidence DESC
                LIMIT 10
                """,
                tuple(params),
            )
        else:
            candidates = db.query(
                """
                SELECT id, signal_type, content, evidence, confidence, source, durability,
                       subject->>'topic' AS topic
                FROM memory_records
                WHERE learner_id = %s
                  AND status = 'active'
                  AND subject->>'topic' ILIKE %s
                ORDER BY confidence DESC
                LIMIT 10
                """,
                (self.learner_id, f"%{topic}%"),
            )

        # Filter candidates to only those whose topic is semantically related
        existing = [r for r in candidates if _topics_related(topic, str(r.get("topic") or ""))]

        if not existing:
            self._insert_signal(signal)
            return "appended"

        # --- Contradiction check: new mastery supersedes existing gap (and vice versa) ---
        contradicts_type = _CONTRADICTIONS.get(signal_type)
        if contradicts_type:
            contradicting = [r for r in existing if r["signal_type"] == contradicts_type]
            for old in contradicting:
                db.execute(
                    "UPDATE memory_records SET status = 'superseded', updated_at = now() WHERE id = %s",
                    (old["id"],),
                )
                logger.info(
                    "Superseded contradicting %s with new %s on topic '%s'",
                    contradicts_type, signal_type, topic,
                )
            # Remove superseded contradicting records from existing list
            existing = [r for r in existing if r["signal_type"] != contradicts_type]

        # If all existing were contradicting and now superseded, just insert
        if not existing:
            self._insert_signal(signal)
            return "superseded"

        # Look for a record with the same signal_type first
        same_type = [r for r in existing if r["signal_type"] == signal_type]
        best_match = same_type[0] if same_type else existing[0]

        existing_confidence = float(best_match["confidence"])
        existing_source = str(best_match["source"])

        conf_delta = new_confidence - existing_confidence

        # preference and fact signals always supersede on same topic —
        # merging contradictory preferences/facts produces nonsense
        if signal_type in ("preference", "fact") and best_match["signal_type"] == signal_type:
            db.execute(
                """
                UPDATE memory_records
                SET status = 'superseded', updated_at = now()
                WHERE id = %s
                """,
                (best_match["id"],),
            )
            self._insert_signal(signal)
            return "superseded"

        if conf_delta > 0.1:
            # New signal is meaningfully stronger — supersede
            db.execute(
                """
                UPDATE memory_records
                SET status = 'superseded', updated_at = now()
                WHERE id = %s
                """,
                (best_match["id"],),
            )
            self._insert_signal(signal)
            return "superseded"

        elif conf_delta < -0.1:
            # Existing is stronger — discard new signal
            return "discarded"

        else:
            # Similar confidence — merge if same signal_type, else append
            if best_match["signal_type"] == signal_type:
                merged_content = self._merge_content(
                    existing_content=str(best_match["content"]),
                    new_content=str(signal.get("content", "")),
                    existing_evidence=best_match.get("evidence"),
                    new_evidence=signal.get("evidence"),
                )
                merged_confidence = self._weighted_confidence(
                    existing_conf=existing_confidence,
                    existing_source=existing_source,
                    new_conf=new_confidence,
                    new_source=new_source,
                )

                new_embedding = get_embedding(
                    merged_content + " " + (signal.get("evidence") or "")
                )
                embedding_val = new_embedding if new_embedding else None

                if embedding_val:
                    db.execute(
                        """
                        UPDATE memory_records
                        SET content = %s,
                            confidence = %s,
                            embedding = %s,
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (
                            merged_content,
                            merged_confidence,
                            embedding_val,
                            best_match["id"],
                        ),
                    )
                else:
                    db.execute(
                        """
                        UPDATE memory_records
                        SET content = %s,
                            confidence = %s,
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (
                            merged_content,
                            merged_confidence,
                            best_match["id"],
                        ),
                    )
                return "merged"
            else:
                # Different signal_type, similar confidence — append
                self._insert_signal(signal)
                return "appended"

    def _merge_content(
        self,
        existing_content: str,
        new_content: str,
        existing_evidence: str | None,
        new_evidence: str | None,
    ) -> str:
        """
        Combine existing and new content into a single coherent string.
        If new content adds nothing new, returns the existing content.
        """
        if new_content.strip() == existing_content.strip():
            return existing_content

        merged = existing_content.rstrip(". ") + ". " + new_content.lstrip(". ")

        if new_evidence and new_evidence not in (existing_evidence or ""):
            merged = merged.rstrip(". ") + f". Additional evidence: {new_evidence}"

        return merged

    def _insert_signal(self, signal: dict) -> str:
        """
        INSERT a signal dict into memory_records with an embedding.
        Returns the newly inserted record UUID as a string.
        """
        subject = signal.get("subject") or {}
        content = str(signal.get("content", ""))
        evidence = signal.get("evidence") or None

        embedding_text = content
        if evidence:
            embedding_text = content + " " + evidence
        embedding = get_embedding(embedding_text)

        record_id = str(uuid.uuid4())
        subject_json = json.dumps(subject, ensure_ascii=False)
        tags: list[str] = signal.get("tags") or []

        if embedding:
            db.execute(
                """
                INSERT INTO memory_records
                    (id, learner_id, signal_type, subject, content, evidence,
                     confidence, durability, source, status, tags, embedding,
                     created_at, updated_at)
                VALUES
                    (%s, %s, %s, %s::jsonb, %s, %s,
                     %s, %s, %s, 'active', %s, %s,
                     now(), now())
                """,
                (
                    record_id,
                    self.learner_id,
                    signal.get("signal_type", "observation"),
                    subject_json,
                    content,
                    evidence,
                    float(signal.get("confidence", 0.5)),
                    signal.get("durability", "medium"),
                    signal.get("source", "manual"),
                    tags,
                    embedding,
                ),
            )
        else:
            db.execute(
                """
                INSERT INTO memory_records
                    (id, learner_id, signal_type, subject, content, evidence,
                     confidence, durability, source, status, tags,
                     created_at, updated_at)
                VALUES
                    (%s, %s, %s, %s::jsonb, %s, %s,
                     %s, %s, %s, 'active', %s,
                     now(), now())
                """,
                (
                    record_id,
                    self.learner_id,
                    signal.get("signal_type", "observation"),
                    subject_json,
                    content,
                    evidence,
                    float(signal.get("confidence", 0.5)),
                    signal.get("durability", "medium"),
                    signal.get("source", "manual"),
                    tags,
                ),
            )

        return record_id

    def _weighted_confidence(
        self,
        existing_conf: float,
        existing_source: str,
        new_conf: float,
        new_source: str,
    ) -> float:
        """
        Compute a reliability-weighted average of two confidence values.

        Source weights:
          canvas / instructor_feedback: 1.0
          quiz_result: 0.9
          canvas_sync: 0.85
          interaction_agent: 0.7
          external_agent: 0.65
          manual: 0.6
          (unknown): 0.65

        Returns a float clamped to [0.0, 1.0].
        """
        w_existing = _SOURCE_WEIGHTS.get(existing_source, _DEFAULT_SOURCE_WEIGHT)
        w_new = _SOURCE_WEIGHTS.get(new_source, _DEFAULT_SOURCE_WEIGHT)

        total_weight = w_existing + w_new
        if total_weight == 0:
            return (existing_conf + new_conf) / 2.0

        weighted = (existing_conf * w_existing + new_conf * w_new) / total_weight
        return max(0.0, min(1.0, weighted))
