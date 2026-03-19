from __future__ import annotations

from backend.service import MemoryService


class ContextService:
    def __init__(self, service: MemoryService) -> None:
        self.service = service

    def get_study_context(
        self,
        *,
        course_id: str | None = None,
        topic: str | None = None,
    ) -> dict:
        enrollments        = self.service.list_records(domain="academic", schema_type="course_enrollment", limit=50)
        knowledge_gaps     = self.service.get_knowledge_gaps(course_id=course_id, resolved=False)
        upcoming_deadlines = self.service.get_upcoming_deadlines(days=14)
        recent_assessments = self.service.list_records(domain="academic", schema_type="assessment_result", limit=20)
        mastery            = self.service.list_records(domain="academic", schema_type="concept_mastery", limit=20)
        study_sessions     = self.service.list_records(domain="academic", schema_type="study_session", limit=10)
        preferences        = self.service.list_records(domain="profile", schema_type="learning_preference", limit=10)

        # Filter by course_id if provided
        if course_id:
            knowledge_gaps = [
                r for r in knowledge_gaps
                if str((r.get("structured") or {}).get("course_id", "")) == str(course_id)
            ]
            mastery = [
                r for r in mastery
                if str((r.get("structured") or {}).get("course_id", "")) == str(course_id)
            ]
            recent_assessments = [
                r for r in recent_assessments
                if str((r.get("structured") or {}).get("course_id", "")) == str(course_id)
            ]

        # Filter by topic if provided
        if topic:
            topic_lower = topic.lower()
            knowledge_gaps = [
                r for r in knowledge_gaps
                if topic_lower in (r.get("summary") or "").lower()
                or topic_lower in str((r.get("structured") or {}).get("topic", "")).lower()
            ]

        context_text = self._assemble_context_text(
            enrollments + knowledge_gaps + upcoming_deadlines + recent_assessments + mastery,
            max_chars=2000,
        )

        return {
            "enrollments":        enrollments,
            "knowledge_gaps":     knowledge_gaps,
            "upcoming_deadlines": upcoming_deadlines,
            "recent_assessments": recent_assessments,
            "mastery":            mastery,
            "study_sessions":     study_sessions,
            "preferences":        preferences,
            "context_text":       context_text,
        }

    def get_career_context(self) -> dict:
        skills          = self.service.list_records(domain="career", schema_type="skill", limit=50)
        career_interests = self.service.list_records(domain="career", schema_type="career_interest", limit=20)
        work_experience = self.service.list_records(domain="career", schema_type="work_experience", limit=20)
        career_goals    = self.service.list_records(domain="goals", schema_type="career_goal", limit=20)

        context_text = self._assemble_context_text(
            skills + career_interests + work_experience + career_goals,
            max_chars=2000,
        )

        return {
            "skills":           skills,
            "career_interests": career_interests,
            "work_experience":  work_experience,
            "career_goals":     career_goals,
            "context_text":     context_text,
        }

    def get_full_context(self) -> dict:
        profile      = self.service.get_profile()
        academic     = self.get_study_context()
        career       = self.get_career_context()
        goals        = self.service.list_records(domain="goals", limit=30)
        interactions = self.service.list_records(domain="interactions", limit=10)

        all_records = (
            list(profile.values() if isinstance(profile, dict) else [])
            + academic.get("enrollments", [])
            + academic.get("knowledge_gaps", [])
            + career.get("skills", [])
            + goals
        )
        all_records_flat = [r for r in all_records if isinstance(r, dict)]
        context_text = self._assemble_context_text(all_records_flat, max_chars=3000)

        return {
            "profile":      profile,
            "academic":     academic,
            "career":       career,
            "goals":        goals,
            "interactions": interactions,
            "context_text": context_text,
        }

    def get_context_for_chat(self, *, query: str) -> str:
        """
        Search memory for query and assemble a context string ready for LLM injection.
        Returns a string formatted as '[domain/schema_type] summary\\n' per record.
        """
        results = self.service.search(query=query, limit=12)
        if not results:
            # Fall back to full study context
            ctx = self.get_study_context()
            results = (
                ctx.get("enrollments", [])[:3]
                + ctx.get("knowledge_gaps", [])[:3]
                + ctx.get("upcoming_deadlines", [])[:3]
                + ctx.get("mastery", [])[:3]
            )
        return self._assemble_context_text(results, max_chars=2000)

    def _assemble_context_text(
        self,
        records: list[dict],
        max_chars: int = 2000,
    ) -> str:
        lines = []
        total = 0
        for r in records:
            if not isinstance(r, dict):
                continue
            domain      = r.get("domain", "")
            schema_type = r.get("schema_type", "")
            summary     = (r.get("summary") or r.get("title") or "").strip()
            if not summary:
                continue
            line = f"[{domain}/{schema_type}] {summary}"
            if total + len(line) > max_chars:
                break
            lines.append(line)
            total += len(line) + 1  # +1 for newline
        return "\n".join(lines)
