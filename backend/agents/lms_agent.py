from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from backend.agents.base import AgentBase
from backend.schema import DOMAIN_ACADEMIC, SOURCE_LMS_AGENT


_PASS1_SYSTEM = """
You are an academic data structuring agent. Extract course structure from Canvas LMS data.

You will receive: course metadata, syllabus body, module list, assignment list.

Extract these record types:
1. course_enrollment: one per course
   structured: {course_id, course_name, course_code, term, current_grade, current_score, enrollment_state}

2. course_schema: one per course if syllabus exists
   structured: {course_id, course_name, topics: [str], learning_objectives: [str], grade_weights: {}, exam_dates: [], topic_schedule: [{week, topic}]}

3. assignment_deadline: one per assignment with a due date
   structured: {course_id, course_name, assignment_id, assignment_name, due_date, points_possible, submission_status}
   valid_until: the due_date ISO string

Return ONLY a JSON array. Each item:
{
  "schema_type": "course_enrollment"|"course_schema"|"assignment_deadline",
  "source_id": "canvas/{course_id}/{type}/{id}",
  "title": "<short label>",
  "structured": {...},
  "summary": "<one sentence natural language>",
  "tags": ["canvas", ...],
  "valid_until": null or ISO date string
}
"""

_PASS2_SYSTEM = """
You are an academic performance analyst. Analyze student grades and submissions to identify knowledge gaps and mastery.

You will receive: course metadata, course schema (topics from syllabus), assignment list with scores.

Extract these record types:
1. assessment_result: one per graded assignment
   structured: {course_id, course_name, assignment_id, assignment_name, score, points_possible, percentage, grade, submitted_at, professor_feedback, topics_assessed: [str]}

2. knowledge_gap: when score < 65% OR professor feedback indicates struggle
   structured: {course_id, course_name, topic, evidence, assignment_id, score_percentage, resolved: false, professor_notes}

3. concept_mastery: when score >= 80%
   structured: {course_id, course_name, concept, evidence, assignment_id, score_percentage}

Be SPECIFIC about topics — use the course schema topics to map what each assignment covers.
If professor_feedback is available, extract specific struggle areas from it.

Return ONLY a JSON array with same structure as pass 1.
"""


@dataclass
class LMSSyncResult:
    course_ids: list[str]
    saved: int
    skipped: int
    errors: list[str]
    llm_calls: int
    llm_fallbacks: int

    def to_dict(self) -> dict:
        return {
            "course_ids":    self.course_ids,
            "saved":         self.saved,
            "skipped":       self.skipped,
            "errors":        self.errors,
            "llm_calls":     self.llm_calls,
            "llm_fallbacks": self.llm_fallbacks,
        }


class LMSAgent(AgentBase):
    def sync(
        self,
        adapter,
        service,
        course_ids: list[str] | None = None,
    ) -> LMSSyncResult:
        total_saved    = 0
        total_skipped  = 0
        total_errors:  list[str] = []
        total_llm      = 0
        total_fallbacks = 0
        synced_course_ids: list[str] = []

        try:
            courses = adapter.get_courses()
        except Exception as exc:
            return LMSSyncResult(
                course_ids=[],
                saved=0,
                skipped=0,
                errors=[f"Failed to fetch courses: {exc}"],
                llm_calls=0,
                llm_fallbacks=0,
            )

        for course in courses:
            cid = str(course.get("id", ""))
            if course_ids and cid not in course_ids:
                continue
            try:
                entries = self._sync_course(course, adapter)
                if entries:
                    saved = service.bulk_upsert(entries=entries)
                    total_saved += saved
                synced_course_ids.append(cid)
            except Exception as exc:
                total_errors.append(f"Course {cid}: {exc}")

        return LMSSyncResult(
            course_ids=synced_course_ids,
            saved=total_saved,
            skipped=total_skipped,
            errors=total_errors,
            llm_calls=total_llm,
            llm_fallbacks=total_fallbacks,
        )

    def _sync_course(self, course: dict, adapter) -> list[dict]:
        course_id = str(course.get("id", ""))
        all_entries: list[dict] = []

        # Fetch canvas data
        try:
            assignments = adapter.get_assignments(course_id)
        except Exception:
            assignments = []

        try:
            modules = adapter.get_modules(course_id)
        except Exception:
            modules = []

        try:
            syllabus = adapter.get_syllabus(course_id)
        except Exception:
            syllabus = {}

        try:
            submissions = adapter.get_submission_summary(course_id)
        except Exception:
            submissions = []

        # Pass 1: course structure
        try:
            pass1_entries = self._pass1(course, modules, assignments, syllabus)
        except Exception:
            pass1_entries = self._rules_pass1(course, assignments)

        all_entries.extend(pass1_entries)

        # Find course_schema entry for pass 2
        course_schema_record = next(
            (e for e in pass1_entries if e.get("schema_type") == "course_schema"),
            None,
        )

        # Fetch enrollments from pass 1
        enrollment_entries = [e for e in pass1_entries if e.get("schema_type") == "course_enrollment"]

        # Pass 2: performance analysis
        try:
            pass2_entries = self._pass2(course, assignments, submissions, course_schema_record)
        except Exception:
            pass2_entries = self._rules_pass2(course, assignments, enrollment_entries)

        all_entries.extend(pass2_entries)
        return all_entries

    def _pass1(
        self,
        course: dict,
        modules: list[dict],
        assignments: list[dict],
        syllabus: dict,
    ) -> list[dict]:
        prompt = json.dumps({
            "course": {
                "id":           course.get("id"),
                "name":         course.get("name"),
                "course_code":  course.get("course_code"),
                "workflow_state": course.get("workflow_state"),
                "term":         (course.get("term") or {}).get("name", ""),
                "enrollments":  course.get("enrollments", []),
            },
            "syllabus_body":  (syllabus.get("syllabus_body") or "")[:3000],
            "modules":        [{"name": m.get("name"), "items_count": m.get("items_count")} for m in modules[:20]],
            "assignments":    [
                {
                    "id":             a.get("id"),
                    "name":           a.get("name"),
                    "due_at":         a.get("due_at"),
                    "points_possible": a.get("points_possible"),
                    "submission_types": a.get("submission_types", []),
                }
                for a in assignments[:50]
            ],
        }, ensure_ascii=False)

        result = self._llm(prompt, system=_PASS1_SYSTEM)
        parsed = self._parse_llm_entries(
            result,
            domain=DOMAIN_ACADEMIC,
            valid_schema_types={"course_enrollment", "course_schema", "assignment_deadline"},
        )
        return parsed if parsed else self._rules_pass1(course, assignments)

    def _pass2(
        self,
        course: dict,
        assignments: list[dict],
        submissions: list[dict],
        course_schema_record: dict | None,
    ) -> list[dict]:
        topics = []
        if course_schema_record:
            topics = (course_schema_record.get("structured") or {}).get("topics", [])

        # Build assignments with scores
        assignments_with_scores = []
        sub_map = {str(s.get("assignment_id", "")): s for s in submissions}
        for a in assignments[:40]:
            aid = str(a.get("id", ""))
            sub = sub_map.get(aid) or a.get("submission") or {}
            score = sub.get("score")
            pp    = a.get("points_possible")
            pct   = None
            if score is not None and pp and float(pp) > 0:
                pct = round(float(score) / float(pp) * 100, 1)
            comments = []
            for c in (sub.get("submission_comments") or [])[:3]:
                if isinstance(c, dict):
                    comments.append(c.get("comment", ""))
            assignments_with_scores.append({
                "id":              a.get("id"),
                "name":            a.get("name"),
                "due_at":          a.get("due_at"),
                "points_possible": pp,
                "score":           score,
                "percentage":      pct,
                "submission_state": sub.get("workflow_state", ""),
                "submitted_at":    sub.get("submitted_at"),
                "professor_feedback": " ".join(comments),
            })

        prompt = json.dumps({
            "course": {
                "id":   course.get("id"),
                "name": course.get("name"),
            },
            "course_topics": topics,
            "assignments":   assignments_with_scores,
        }, ensure_ascii=False)

        result = self._llm(prompt, system=_PASS2_SYSTEM)
        parsed = self._parse_llm_entries(
            result,
            domain=DOMAIN_ACADEMIC,
            valid_schema_types={"assessment_result", "knowledge_gap", "concept_mastery"},
        )
        return parsed if parsed else self._rules_pass2(course, assignments, [])

    def _rules_pass1(self, course: dict, assignments: list[dict]) -> list[dict]:
        """Fallback rules-based extraction for pass 1."""
        entries: list[dict] = []
        course_id   = str(course.get("id", ""))
        course_name = course.get("name", "")
        course_code = course.get("course_code", "")
        term        = (course.get("term") or {}).get("name", "")

        # Enrollment record
        enrollments  = course.get("enrollments") or []
        current_grade  = ""
        current_score  = None
        enrollment_state = "active"
        if enrollments:
            e = enrollments[0]
            current_grade  = e.get("computed_current_grade", "") or ""
            current_score  = e.get("computed_current_score")
            enrollment_state = e.get("enrollment_state", "active")

        entries.append({
            "domain":      DOMAIN_ACADEMIC,
            "schema_type": "course_enrollment",
            "source":      SOURCE_LMS_AGENT,
            "source_id":   f"canvas/{course_id}/enrollment/self",
            "title":       f"Enrolled: {course_name}",
            "structured":  {
                "course_id":        course_id,
                "course_name":      course_name,
                "course_code":      course_code,
                "term":             term,
                "current_grade":    current_grade,
                "current_score":    current_score,
                "enrollment_state": enrollment_state,
            },
            "summary":     f"Enrolled in {course_name} ({course_code}), term: {term}.",
            "tags":        ["canvas", "enrollment"],
            "confidence":  0.95,
            "valid_until": None,
        })

        # Assignment deadlines
        for a in assignments:
            due_at = a.get("due_at")
            if not due_at:
                continue
            aid  = str(a.get("id", ""))
            name = a.get("name", "")
            sub  = a.get("submission") or {}
            entries.append({
                "domain":      DOMAIN_ACADEMIC,
                "schema_type": "assignment_deadline",
                "source":      SOURCE_LMS_AGENT,
                "source_id":   f"canvas/{course_id}/deadline/{aid}",
                "title":       f"{name} — {course_name}",
                "structured":  {
                    "course_id":        course_id,
                    "course_name":      course_name,
                    "assignment_id":    aid,
                    "assignment_name":  name,
                    "due_date":         due_at,
                    "points_possible":  a.get("points_possible"),
                    "submission_status": sub.get("workflow_state", "unsubmitted"),
                },
                "summary":     f"{name} due {due_at[:10] if due_at else 'TBD'} in {course_name}.",
                "tags":        ["canvas", "deadline"],
                "confidence":  0.95,
                "valid_until": due_at,
            })

        return entries

    def _rules_pass2(
        self,
        course: dict,
        assignments: list[dict],
        enrollments: list[dict],
    ) -> list[dict]:
        """Fallback rules-based extraction for pass 2."""
        entries: list[dict] = []
        course_id   = str(course.get("id", ""))
        course_name = course.get("name", "")

        for a in assignments:
            sub = a.get("submission") or {}
            score = sub.get("score")
            pp    = a.get("points_possible")
            if score is None or not pp or float(pp) <= 0:
                continue
            pct  = round(float(score) / float(pp) * 100, 1)
            aid  = str(a.get("id", ""))
            name = a.get("name", "")

            entries.append({
                "domain":      DOMAIN_ACADEMIC,
                "schema_type": "assessment_result",
                "source":      SOURCE_LMS_AGENT,
                "source_id":   f"canvas/{course_id}/assessment/{aid}",
                "title":       f"{name}: {pct}%",
                "structured":  {
                    "course_id":       course_id,
                    "course_name":     course_name,
                    "assignment_id":   aid,
                    "assignment_name": name,
                    "score":           score,
                    "points_possible": pp,
                    "percentage":      pct,
                    "grade":           sub.get("grade", ""),
                    "submitted_at":    sub.get("submitted_at"),
                    "professor_feedback": "",
                    "topics_assessed": [],
                },
                "summary":     f"Scored {pct}% on {name} in {course_name}.",
                "tags":        ["canvas", "grade"],
                "confidence":  0.9,
                "valid_until": None,
            })

            if pct < 65:
                entries.append({
                    "domain":      DOMAIN_ACADEMIC,
                    "schema_type": "knowledge_gap",
                    "source":      SOURCE_LMS_AGENT,
                    "source_id":   f"canvas/{course_id}/gap/{aid}",
                    "title":       f"Gap: {name} in {course_name}",
                    "structured":  {
                        "course_id":       course_id,
                        "course_name":     course_name,
                        "topic":           name,
                        "evidence":        f"Scored {pct}% on {name}",
                        "assignment_id":   aid,
                        "score_percentage": pct,
                        "resolved":        False,
                        "professor_notes": "",
                    },
                    "summary":     f"Knowledge gap in {course_name}: {name}. Scored {pct}%.",
                    "tags":        ["canvas", "gap"],
                    "confidence":  0.8,
                    "valid_until": None,
                })
            elif pct >= 80:
                entries.append({
                    "domain":      DOMAIN_ACADEMIC,
                    "schema_type": "concept_mastery",
                    "source":      SOURCE_LMS_AGENT,
                    "source_id":   f"canvas/{course_id}/mastery/{aid}",
                    "title":       f"Mastered: {name} in {course_name}",
                    "structured":  {
                        "course_id":       course_id,
                        "course_name":     course_name,
                        "concept":         name,
                        "evidence":        f"Scored {pct}% on {name}",
                        "assignment_id":   aid,
                        "score_percentage": pct,
                    },
                    "summary":     f"Mastered {name} in {course_name} with {pct}% score.",
                    "tags":        ["canvas", "mastery"],
                    "confidence":  0.85,
                    "valid_until": None,
                })

        return entries

    def _parse_llm_entries(
        self,
        llm_result: dict,
        domain: str,
        valid_schema_types: set[str],
    ) -> list[dict]:
        """
        Parse LLM output into a list of entry dicts compatible with service.bulk_upsert.
        Always returns a list (never raises).
        """
        try:
            raw = self._extract_json(llm_result)
        except Exception:
            return []

        if not isinstance(raw, list):
            return []

        entries: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            schema_type = str(item.get("schema_type", ""))
            if schema_type not in valid_schema_types:
                continue
            source_id = item.get("source_id")
            if not source_id:
                continue
            structured = item.get("structured") or {}
            if not isinstance(structured, dict):
                structured = {}

            entries.append({
                "domain":      domain,
                "schema_type": schema_type,
                "source":      SOURCE_LMS_AGENT,
                "source_id":   str(source_id),
                "title":       str(item.get("title", "")),
                "structured":  structured,
                "summary":     str(item.get("summary", "")),
                "tags":        [str(t) for t in (item.get("tags") or []) if t],
                "confidence":  float(item.get("confidence", 0.85)),
                "valid_until": item.get("valid_until"),
            })

        return entries
