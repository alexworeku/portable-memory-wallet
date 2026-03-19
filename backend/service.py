from __future__ import annotations

from typing import Any

from backend.schema import (
    validate_domain,
    validate_schema_type,
    build_summary,
    DOMAIN_PROFILE,
)
from backend.store import MemoryStore


class MemoryServiceError(ValueError):
    """Raised for validation or logical errors in MemoryService."""


class MemoryService:
    def __init__(self, store: MemoryStore, learner_id: str) -> None:
        self.store = store
        self.learner_id = learner_id

    # ------------------------------------------------------------------
    # Create / upsert
    # ------------------------------------------------------------------

    def create_record(
        self,
        *,
        domain: str,
        schema_type: str,
        source: str = "manual",
        source_id: str | None = None,
        title: str,
        structured: dict | None = None,
        summary: str = "",
        tags: list[str] | None = None,
        confidence: float = 0.8,
        verified_by_student: bool = False,
        valid_until: str | None = None,
    ) -> dict:
        validate_domain(domain)
        validate_schema_type(schema_type, domain)
        structured = structured or {}
        tags = tags or []
        if not summary:
            summary = build_summary(schema_type, structured, title)
        return self.store.create(
            learner_id=self.learner_id,
            domain=domain,
            schema_type=schema_type,
            source=source,
            source_id=source_id,
            title=title,
            structured=structured,
            summary=summary,
            tags=tags,
            confidence=confidence,
            verified_by_student=verified_by_student,
            valid_until=valid_until,
        )

    def upsert_record(
        self,
        *,
        domain: str,
        schema_type: str,
        source: str,
        source_id: str,
        title: str,
        structured: dict | None = None,
        summary: str = "",
        tags: list[str] | None = None,
        confidence: float = 0.8,
        valid_until: str | None = None,
    ) -> dict:
        if not source_id:
            raise MemoryServiceError("source_id is required for upsert_record.")
        validate_domain(domain)
        validate_schema_type(schema_type, domain)
        structured = structured or {}
        tags = tags or []
        if not summary:
            summary = build_summary(schema_type, structured, title)
        return self.store.upsert_by_source_id(
            learner_id=self.learner_id,
            domain=domain,
            schema_type=schema_type,
            source=source,
            source_id=source_id,
            title=title,
            structured=structured,
            summary=summary,
            tags=tags,
            confidence=confidence,
            valid_until=valid_until,
        )

    def bulk_upsert(self, *, entries: list[dict]) -> int:
        validated: list[dict] = []
        for e in entries:
            domain      = str(e.get("domain", ""))
            schema_type = str(e.get("schema_type", ""))
            try:
                validate_domain(domain)
                validate_schema_type(schema_type, domain)
            except ValueError:
                continue  # skip invalid entries
            structured = e.get("structured") or {}
            title      = str(e.get("title", ""))
            summary    = str(e.get("summary", ""))
            if not summary:
                summary = build_summary(schema_type, structured, title)
            validated.append({
                "domain":      domain,
                "schema_type": schema_type,
                "source":      str(e.get("source", "manual")),
                "source_id":   e.get("source_id"),
                "title":       title,
                "structured":  structured,
                "summary":     summary,
                "tags":        e.get("tags") or [],
                "confidence":  float(e.get("confidence", 0.8)),
                "valid_until": e.get("valid_until"),
            })
        if not validated:
            return 0
        return self.store.bulk_upsert(learner_id=self.learner_id, entries=validated)

    # ------------------------------------------------------------------
    # Update / delete / verify
    # ------------------------------------------------------------------

    def update_record(self, *, record_id: str, **fields) -> dict:
        result = self.store.update(
            learner_id=self.learner_id,
            record_id=record_id,
            **fields,
        )
        if result is None:
            raise MemoryServiceError(f"Record {record_id!r} not found.")
        return result

    def delete_record(self, *, record_id: str) -> bool:
        return self.store.delete(learner_id=self.learner_id, record_id=record_id)

    def verify_record(self, *, record_id: str) -> dict:
        result = self.store.verify(learner_id=self.learner_id, record_id=record_id)
        if result is None:
            raise MemoryServiceError(f"Record {record_id!r} not found.")
        return result

    def get_record(self, *, record_id: str) -> dict | None:
        return self.store.get(learner_id=self.learner_id, record_id=record_id)

    # ------------------------------------------------------------------
    # List / search
    # ------------------------------------------------------------------

    def list_records(
        self,
        *,
        domain: str | None = None,
        schema_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        return self.store.list_records(
            learner_id=self.learner_id,
            domain=domain,
            schema_type=schema_type,
            limit=limit,
            offset=offset,
        )

    def search(
        self,
        *,
        query: str,
        domain: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        return self.store.search(
            learner_id=self.learner_id,
            query=query,
            domain=domain,
            limit=limit,
        )

    def get_upcoming_deadlines(self, *, days: int = 14) -> list[dict]:
        return self.store.get_upcoming_deadlines(learner_id=self.learner_id, days=days)

    def get_knowledge_gaps(
        self,
        *,
        course_id: str | None = None,
        resolved: bool = False,
    ) -> list[dict]:
        return self.store.get_knowledge_gaps(
            learner_id=self.learner_id,
            course_id=course_id,
            resolved=resolved,
        )

    # ------------------------------------------------------------------
    # Profile aggregate
    # ------------------------------------------------------------------

    def get_profile(self) -> dict[str, Any]:
        records = self.store.list_records(
            learner_id=self.learner_id,
            domain=DOMAIN_PROFILE,
            limit=100,
        )
        identity    = None
        background  = None
        preferences = []
        for r in records:
            st = r.get("schema_type", "")
            if st == "identity" and identity is None:
                identity = r
            elif st == "background" and background is None:
                background = r
            elif st == "learning_preference":
                preferences.append(r)
        return {
            "identity":    identity,
            "preferences": preferences,
            "background":  background,
        }
