"""
Canvas → Memory Wallet ETL pipeline.

Three explicit phases:
  1. Extract  — fetch all Canvas JSON for all requested courses in one pass.
  2. Transform — flatten/map every entity into typed MemoryEntry records (pure,
                 no I/O).  One Canvas entity can produce entries in multiple
                 buckets simultaneously.
  3. Load     — bulk-upsert all entries in a single SQL round-trip per batch.

Bucket routing table
────────────────────
Canvas entity       Condition                Target bucket
──────────────────  ───────────────────────  ─────────────────
Course              always                   profile
Enrollment (self)   always                   profile
                    has current_score        performance
                    score < 60 %             knowledge_gaps
                    score ≥ 80 %             mastery
Section             always                   profile
Module              always                   progress
Assignment          has due_at               schedule
                    has submission.score     performance
                    score < 60 %             knowledge_gaps
                    score ≥ 80 %             mastery
Quiz                has due_at               schedule
Announcement        always                   schedule
Page                always                   progress

All keys are deterministic (canvas/<type>/<id>[/<sub>]) so re-syncing
upserts rather than duplicating.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from backend.canvas_adapter import CanvasAdapter
from backend.wallet import PMWWalletService


# ---------------------------------------------------------------------------
# DTOs
# ---------------------------------------------------------------------------

@dataclass
class MemoryEntry:
    bucket: str
    key: str       # deterministic — used for upsert
    title: str
    text: str
    tags: list[str] = field(default_factory=list)
    source: str = "canvas"

    def as_store_dict(self) -> dict[str, Any]:
        return {
            "bucket_slug":   self.bucket,
            "memory_key":    self.key,
            "title":         self.title,
            "content_text":  self.text,
            "tags":          list(self.tags),
            "attributes":    {},
            "source":        self.source,
        }


@dataclass
class SyncResult:
    course_ids:    list[str]            = field(default_factory=list)
    saved:         int                  = 0
    skipped:       int                  = 0
    errors:        list[dict[str, Any]] = field(default_factory=list)
    bucket_counts: dict[str, int]       = field(default_factory=dict)

    def add_error(self, context: str, exc: Exception) -> None:
        self.errors.append({"context": context, "error": str(exc)})

    def to_dict(self) -> dict[str, Any]:
        return {
            "course_ids":    self.course_ids,
            "saved":         self.saved,
            "skipped":       self.skipped,
            "errors":        self.errors,
            "bucket_counts": self.bucket_counts,
        }


# ---------------------------------------------------------------------------
# Transform — pure mapping, no I/O
# ---------------------------------------------------------------------------

class CanvasBucketMapper:
    """
    Maps Canvas entity dicts to MemoryEntry objects.
    All methods are pure functions (no I/O, no side-effects).
    """

    GAP_THRESHOLD     = 60.0
    MASTERY_THRESHOLD = 80.0

    def map_course(self, course: dict) -> list[MemoryEntry]:
        cid   = course.get("id", "")
        name  = course.get("name") or course.get("course_code") or f"Course {cid}"
        code  = course.get("course_code", "")
        state = course.get("workflow_state", "")
        term  = (course.get("term") or {}).get("name", "")
        enrol = (course.get("enrollments") or [{}])[0]
        role  = enrol.get("type", "StudentEnrollment").replace("Enrollment", "")
        return [MemoryEntry(
            bucket="profile",
            key=f"canvas/course/{cid}",
            title=f"Enrolled: {name}",
            text=(
                f"Course: {name}\n"
                f"Code: {code}\n"
                f"Term: {term}\n"
                f"Role: {role}\n"
                f"Status: {state}"
            ),
            tags=["canvas", "course", "enrollment"],
        )]

    def map_enrollment(self, enrollment: dict, course_name: str) -> list[MemoryEntry]:
        eid   = enrollment.get("id", "")
        user  = enrollment.get("user") or {}
        uname = user.get("name") or user.get("login_id") or "Learner"
        state = enrollment.get("enrollment_state", "")
        grades = enrollment.get("grades") or {}
        current_score = grades.get("current_score")
        final_score   = grades.get("final_score")
        current_grade = grades.get("current_grade") or grades.get("final_grade")

        entries: list[MemoryEntry] = [MemoryEntry(
            bucket="profile",
            key=f"canvas/enrollment/{eid}",
            title=f"Enrollment: {course_name}",
            text=(
                f"Learner: {uname}\n"
                f"Course: {course_name}\n"
                f"Status: {state}"
            ),
            tags=["canvas", "enrollment"],
        )]

        score_display = current_score if current_score is not None else final_score
        if score_display is not None:
            entries.append(MemoryEntry(
                bucket="performance",
                key=f"canvas/enrollment/{eid}/grade",
                title=f"Overall grade: {course_name}",
                text=(
                    f"Course: {course_name}\n"
                    f"Current score: {current_score if current_score is not None else 'N/A'}%\n"
                    f"Final score: {final_score if final_score is not None else 'N/A'}%\n"
                    f"Grade: {current_grade or 'N/A'}"
                ),
                tags=["canvas", "grade", "performance"],
            ))
            pct = float(score_display)
            if pct < self.GAP_THRESHOLD:
                entries.append(MemoryEntry(
                    bucket="knowledge_gaps",
                    key=f"canvas/enrollment/{eid}/gap",
                    title=f"Low overall grade: {course_name}",
                    text=(
                        f"Overall course score of {pct:.1f}% in '{course_name}' is below 60%. "
                        f"Indicates broad difficulty with course material."
                    ),
                    tags=["canvas", "knowledge_gap", "overall"],
                ))
            elif pct >= self.MASTERY_THRESHOLD:
                entries.append(MemoryEntry(
                    bucket="mastery",
                    key=f"canvas/enrollment/{eid}/mastery",
                    title=f"Strong overall grade: {course_name}",
                    text=(
                        f"Overall course score of {pct:.1f}% in '{course_name}' demonstrates "
                        f"strong grasp of course material."
                    ),
                    tags=["canvas", "mastery", "overall"],
                ))

        return entries

    def map_section(self, section: dict, course_name: str) -> list[MemoryEntry]:
        sid  = section.get("id", "")
        name = section.get("name") or f"Section {sid}"
        return [MemoryEntry(
            bucket="profile",
            key=f"canvas/section/{sid}",
            title=f"Section: {name}",
            text=f"Section: {name}\nCourse: {course_name}",
            tags=["canvas", "section"],
        )]

    def map_module(self, module: dict, course_name: str) -> list[MemoryEntry]:
        mid       = module.get("id", "")
        name      = module.get("name") or f"Module {mid}"
        state     = module.get("state") or "locked"
        count     = module.get("items_count", 0)
        completed = module.get("completed_at")
        items     = module.get("items") or []
        item_titles = [i.get("title", "") for i in items if i.get("title")]

        text = (
            f"Module: {name}\n"
            f"Course: {course_name}\n"
            f"Status: {state}\n"
            f"Items: {count}"
        )
        if completed:
            text += f"\nCompleted: {completed}"
        if item_titles:
            text += f"\nContent: {', '.join(item_titles[:5])}"

        return [MemoryEntry(
            bucket="progress",
            key=f"canvas/module/{mid}",
            title=f"Module: {name}",
            text=text,
            tags=["canvas", "module", state],
        )]

    def map_assignment(self, assignment: dict, course_name: str) -> list[MemoryEntry]:
        aid       = assignment.get("id", "")
        name      = assignment.get("name") or f"Assignment {aid}"
        due_at    = assignment.get("due_at")
        pts       = assignment.get("points_possible")
        sub       = assignment.get("submission") or {}
        score     = sub.get("score")
        grade     = sub.get("grade")
        sub_state = sub.get("workflow_state", "unsubmitted")
        lock_at   = assignment.get("lock_at")
        unlock    = assignment.get("unlock_at")

        entries: list[MemoryEntry] = []

        if due_at or lock_at:
            deadline = due_at or lock_at
            text = (
                f"Assignment: {name}\n"
                f"Course: {course_name}\n"
                f"Due: {deadline}\n"
                f"Points: {pts if pts is not None else 'ungraded'}\n"
                f"Status: {sub_state}"
            )
            if unlock:
                text += f"\nAvailable from: {unlock}"
            entries.append(MemoryEntry(
                bucket="schedule",
                key=f"canvas/assignment/{aid}/due",
                title=f"Due: {name}",
                text=text,
                tags=["canvas", "assignment", "deadline"],
            ))

        if score is not None and pts:
            pct = (float(score) / float(pts) * 100) if float(pts) > 0 else 0.0
            entries.append(MemoryEntry(
                bucket="performance",
                key=f"canvas/assignment/{aid}/score",
                title=f"Score: {name}",
                text=(
                    f"Assignment: {name}\n"
                    f"Course: {course_name}\n"
                    f"Score: {score}/{pts} ({pct:.1f}%)\n"
                    f"Grade: {grade or 'N/A'}\n"
                    f"Submitted: {sub.get('submitted_at') or 'N/A'}"
                ),
                tags=["canvas", "assignment", "grade"],
            ))
            if pct < self.GAP_THRESHOLD:
                entries.append(MemoryEntry(
                    bucket="knowledge_gaps",
                    key=f"canvas/assignment/{aid}/gap",
                    title=f"Gap: {name}",
                    text=(
                        f"Low score on '{name}' in {course_name}: "
                        f"{score}/{pts} ({pct:.1f}%). "
                        f"Assignment topic may be a knowledge gap."
                    ),
                    tags=["canvas", "knowledge_gap", "assignment"],
                ))
            elif pct >= self.MASTERY_THRESHOLD:
                entries.append(MemoryEntry(
                    bucket="mastery",
                    key=f"canvas/assignment/{aid}/mastery",
                    title=f"Mastery: {name}",
                    text=(
                        f"Strong score on '{name}' in {course_name}: "
                        f"{score}/{pts} ({pct:.1f}%). "
                        f"Demonstrates mastery of this assignment topic."
                    ),
                    tags=["canvas", "mastery", "assignment"],
                ))

        return entries

    def map_quiz(self, quiz: dict, course_name: str) -> list[MemoryEntry]:
        qid    = quiz.get("id", "")
        title  = quiz.get("title") or f"Quiz {qid}"
        due_at = quiz.get("due_at")
        pts    = quiz.get("points_possible")
        qtype  = quiz.get("quiz_type", "")
        qs     = quiz.get("question_count", 0)

        if not due_at:
            return []
        return [MemoryEntry(
            bucket="schedule",
            key=f"canvas/quiz/{qid}/due",
            title=f"Quiz due: {title}",
            text=(
                f"Quiz: {title}\n"
                f"Course: {course_name}\n"
                f"Due: {due_at}\n"
                f"Points: {pts if pts is not None else 'ungraded'}\n"
                f"Questions: {qs}\n"
                f"Type: {qtype}"
            ),
            tags=["canvas", "quiz", "deadline"],
        )]

    def map_announcement(self, announcement: dict, course_name: str) -> list[MemoryEntry]:
        anid    = announcement.get("id", "")
        title   = announcement.get("title") or f"Announcement {anid}"
        posted  = announcement.get("posted_at") or announcement.get("created_at", "")
        message = _strip_html(announcement.get("message") or "")[:300]
        return [MemoryEntry(
            bucket="schedule",
            key=f"canvas/announcement/{anid}",
            title=f"Announcement: {title}",
            text=(
                f"Title: {title}\n"
                f"Course: {course_name}\n"
                f"Posted: {posted}\n"
                f"Message: {message}"
            ),
            tags=["canvas", "announcement"],
        )]

    def map_page(self, page: dict, course_name: str) -> list[MemoryEntry]:
        pid     = page.get("page_id") or page.get("url") or ""
        title   = page.get("title") or f"Page {pid}"
        updated = page.get("updated_at") or page.get("created_at", "")
        status  = "published" if page.get("published") else "unpublished"
        return [MemoryEntry(
            bucket="progress",
            key=f"canvas/page/{_slug(str(pid))}",
            title=f"Page: {title}",
            text=(
                f"Page: {title}\n"
                f"Course: {course_name}\n"
                f"Status: {status}\n"
                f"Updated: {updated}"
            ),
            tags=["canvas", "page", status],
        )]


# ---------------------------------------------------------------------------
# Pipeline — Extract → Transform → Load
# ---------------------------------------------------------------------------

class CanvasPipeline:
    """
    ETL pipeline: all Canvas data is fetched first (Extract), mapped in memory
    (Transform), then written to the DB in one bulk upsert (Load).
    """

    def __init__(self, adapter: CanvasAdapter, wallet: PMWWalletService) -> None:
        self.adapter = adapter
        self.wallet  = wallet
        self.mapper  = CanvasBucketMapper()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def sync(self, course_ids: list[str] | None = None) -> SyncResult:
        result = SyncResult()

        # Phase 1 — Extract
        raw = self._extract(course_ids, result)
        if not result.course_ids:
            return result

        # Phase 2 — Transform (pure, no I/O)
        entries = self._transform(raw, result)

        # Phase 3 — Load (single bulk upsert)
        self._load(entries, result)

        return result

    # ------------------------------------------------------------------
    # Phase 1: Extract
    # ------------------------------------------------------------------

    def _extract(
        self,
        course_ids: list[str] | None,
        result: SyncResult,
    ) -> dict[str, Any]:
        raw: dict[str, Any] = {
            "courses":       [],
            "enrollments":   {},
            "sections":      {},
            "modules":       {},
            "assignments":   {},
            "quizzes":       {},
            "announcements": {},
            "pages":         {},
        }

        try:
            raw["courses"] = self.adapter.get_courses()
        except Exception as exc:
            result.add_error("get_courses", exc)
            return raw

        for course in raw["courses"]:
            cid = str(course.get("id", ""))
            if course_ids and cid not in course_ids:
                continue
            result.course_ids.append(cid)

            _fetch = [
                ("enrollments",   lambda c=cid: self.adapter.get_enrollments(c)),
                ("sections",      lambda c=cid: self.adapter.get_sections(c)),
                ("modules",       lambda c=cid: self.adapter.get_modules(c)),
                ("assignments",   lambda c=cid: self.adapter.get_assignments(c)),
                ("quizzes",       lambda c=cid: self.adapter.get_quizzes(c)),
                ("announcements", lambda c=cid: self.adapter.get_announcements(c)),
                ("pages",         lambda c=cid: self.adapter.get_pages(c)),
            ]
            for entity, fetch in _fetch:
                try:
                    raw[entity][cid] = fetch()
                except Exception as exc:
                    result.add_error(f"course {cid} {entity}", exc)
                    raw[entity][cid] = []

        return raw

    # ------------------------------------------------------------------
    # Phase 2: Transform (pure — no I/O)
    # ------------------------------------------------------------------

    def _transform(
        self,
        raw: dict[str, Any],
        result: SyncResult,
    ) -> list[MemoryEntry]:
        all_entries: list[MemoryEntry] = []

        for course in raw["courses"]:
            cid   = str(course.get("id", ""))
            if cid not in result.course_ids:
                continue
            cname = course.get("name") or course.get("course_code") or f"Course {cid}"

            all_entries.extend(self.mapper.map_course(course))

            for enr  in raw["enrollments"].get(cid, []):
                all_entries.extend(self.mapper.map_enrollment(enr, cname))
            for sec  in raw["sections"].get(cid, []):
                all_entries.extend(self.mapper.map_section(sec, cname))
            for mod  in raw["modules"].get(cid, []):
                all_entries.extend(self.mapper.map_module(mod, cname))
            for asgn in raw["assignments"].get(cid, []):
                all_entries.extend(self.mapper.map_assignment(asgn, cname))
            for quiz in raw["quizzes"].get(cid, []):
                all_entries.extend(self.mapper.map_quiz(quiz, cname))
            for ann  in raw["announcements"].get(cid, []):
                all_entries.extend(self.mapper.map_announcement(ann, cname))
            for page in raw["pages"].get(cid, []):
                all_entries.extend(self.mapper.map_page(page, cname))

        return all_entries

    # ------------------------------------------------------------------
    # Phase 3: Load (bulk upsert)
    # ------------------------------------------------------------------

    def _load(self, entries: list[MemoryEntry], result: SyncResult) -> None:
        store_dicts = [e.as_store_dict() for e in entries]

        saved, skipped, errors = self.wallet.bulk_canvas_sync(store_dicts)

        result.saved   += saved
        result.skipped += skipped
        result.errors.extend(errors)

        # Tally per-bucket counts from the allowed entries
        for e, d in zip(entries, store_dicts):
            # entry is counted if it was not skipped (approximate: count all
            # entries minus skipped, distributed by the mapper's bucket)
            pass
        # Accurate per-bucket count: tally from the entries that were sent
        # (skipped entries are Cedar-blocked buckets, not individual rows)
        allowed_buckets = {d["bucket_slug"] for d in store_dicts}
        for e in entries:
            if e.bucket in allowed_buckets:
                result.bucket_counts[e.bucket] = result.bucket_counts.get(e.bucket, 0) + 1


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

_HTML_TAG  = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")
_SLUG_CLEAN = re.compile(r"[^a-z0-9]+")


def _strip_html(html: str) -> str:
    text = _HTML_TAG.sub(" ", html)
    return _WHITESPACE.sub(" ", text).strip()


def _slug(value: str) -> str:
    return _SLUG_CLEAN.sub("-", value.lower()).strip("-")[:60] or "page"
