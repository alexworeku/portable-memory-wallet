from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from backend.agents.base import AgentBase
from backend.schema import SOURCE_CHAT


_SYSTEM = """
You are a learning memory assistant. Analyze a completed AI tutoring conversation and extract memory records.

Given: user message, assistant response, existing learner context.

Always extract:
1. session_summary: what was discussed, key insights, topics covered
   structured: {topics: [str], insights: [str], follow_up_items: [str], session_type: "study"|"career"|"general"}

Optionally extract (only if clearly evident):
2. knowledge_gap: if student expressed confusion or got something wrong
   structured: {topic, course_name, evidence, resolved: false}
   confidence: 0.6 (lower — inferred from chat)

3. concept_mastery: if student clearly demonstrated understanding
   structured: {concept, course_name, evidence}
   confidence: 0.5 (lower — inferred)

4. learning_preference: if student expressed how they like to learn
   structured: {preference_type, description, observed_from: "chat"}

5. agent_observation: notable patterns worth tracking
   structured: {observation, context}

Return ONLY a JSON array. Each item:
{
  "domain": "academic"|"profile"|"interactions",
  "schema_type": "session_summary"|"knowledge_gap"|"concept_mastery"|"learning_preference"|"agent_observation",
  "source_id": "chat/{session_tag}/{schema_type}",
  "title": "<short label>",
  "structured": {...},
  "summary": "<natural language>",
  "tags": [...],
  "confidence": 0.5-0.9
}
"""

_VALID_SCHEMA_TYPES = {
    "session_summary",
    "knowledge_gap",
    "concept_mastery",
    "learning_preference",
    "agent_observation",
}

_SCHEMA_TO_DOMAIN = {
    "session_summary":    "interactions",
    "knowledge_gap":      "academic",
    "concept_mastery":    "academic",
    "learning_preference": "profile",
    "agent_observation":  "interactions",
}


@dataclass
class InferredRecord:
    domain: str
    schema_type: str
    source_id: str
    title: str
    structured: dict
    summary: str
    tags: list[str]
    confidence: float

    def to_dict(self) -> dict:
        return {
            "domain":      self.domain,
            "schema_type": self.schema_type,
            "source_id":   self.source_id,
            "title":       self.title,
            "structured":  self.structured,
            "summary":     self.summary,
            "tags":        self.tags,
            "confidence":  self.confidence,
        }


class InteractionAgent(AgentBase):
    def infer_from_chat(
        self,
        *,
        user_message: str,
        assistant_response: str,
        session_id: str | None = None,
        existing_context: str = "",
    ) -> list[InferredRecord]:
        session_tag = session_id or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        prompt = json.dumps({
            "user_message":      user_message[:2000],
            "assistant_response": assistant_response[:2000],
            "existing_context":  existing_context[:1000],
        }, ensure_ascii=False)

        try:
            result = self._llm(prompt, system=_SYSTEM)
            return self._parse_records(result, session_tag)
        except Exception:
            return []

    def _parse_records(
        self,
        llm_result: dict,
        session_id: str,
    ) -> list[InferredRecord]:
        try:
            raw = self._extract_json(llm_result)
        except Exception:
            return []

        if not isinstance(raw, list):
            return []

        records: list[InferredRecord] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            schema_type = str(item.get("schema_type", ""))
            if schema_type not in _VALID_SCHEMA_TYPES:
                continue

            domain = _SCHEMA_TO_DOMAIN.get(schema_type, "interactions")
            # Override with item's domain if valid
            item_domain = str(item.get("domain", ""))
            if item_domain in ("academic", "profile", "interactions"):
                domain = item_domain

            source_id = str(item.get("source_id", ""))
            if not source_id:
                source_id = f"chat/{session_id}/{schema_type}"

            structured = item.get("structured") or {}
            if not isinstance(structured, dict):
                structured = {}

            records.append(InferredRecord(
                domain=domain,
                schema_type=schema_type,
                source_id=source_id,
                title=str(item.get("title", schema_type.replace("_", " ").title())),
                structured=structured,
                summary=str(item.get("summary", "")),
                tags=[str(t) for t in (item.get("tags") or []) if t],
                confidence=float(item.get("confidence", 0.7)),
            ))

        return records
