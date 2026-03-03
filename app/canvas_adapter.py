from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

from app.schema import (
    AnnouncementRecord,
    CourseRecord,
    DeadlineRecord,
    LearnerContextPatch,
    ProvenanceInfo,
)
from app.utils import AppConfig, SyntheticAnonymizer, utc_now_iso


class CanvasAPIError(RuntimeError):
    """Raised when Canvas returns an unexpected response."""


@dataclass(slots=True)
class CanvasAdapter:
    config: AppConfig
    synthetic_mode: bool = False

    def sync(self) -> LearnerContextPatch:
        if not self.config.canvas_base_url or not self.config.canvas_access_token:
            raise RuntimeError("CANVAS_BASE_URL and CANVAS_ACCESS_TOKEN are required for sync_canvas")

        sync_ts = utc_now_iso()
        courses_payload = self._paginate(
            "/api/v1/courses?enrollment_state=active&include[]=term&include[]=teachers&per_page=100"
        )
        courses_payload = self._filter_courses(courses_payload)
        anonymizer = SyntheticAnonymizer() if self.synthetic_mode else None

        courses: list[CourseRecord] = []
        deadlines: list[DeadlineRecord] = []
        announcements: list[AnnouncementRecord] = []
        synced_ids: list[int] = []

        for raw_course in courses_payload:
            course_id = raw_course["id"]
            synced_ids.append(course_id)
            course_ref = f"canvas:{course_id}"
            provenance = ProvenanceInfo(source="canvas", captured_at=sync_ts)
            course_name = raw_course.get("name") or f"Course {course_id}"
            course_code = raw_course.get("course_code")
            teachers = [
                teacher.get("display_name")
                for teacher in raw_course.get("teachers", [])
                if teacher.get("display_name")
            ]
            if anonymizer:
                course_name = anonymizer.course_name(str(course_id), course_name)
                course_code = anonymizer.course_code(str(course_id), course_code or course_name)
                teachers = [anonymizer.person(name) for name in teachers]

            courses.append(
                CourseRecord(
                    course_id=course_ref,
                    name=course_name,
                    code=course_code,
                    term=(raw_course.get("term") or {}).get("name"),
                    instructors=teachers,
                    provenance=provenance,
                )
            )

            for assignment in self._paginate(
                f"/api/v1/courses/{course_id}/assignments?order_by=due_at&per_page=100"
            ):
                title = assignment.get("name") or f"Assignment {assignment.get('id')}"
                if anonymizer:
                    title = anonymizer.title(f"assignment:{assignment.get('id')}", "Assignment")
                deadlines.append(
                    DeadlineRecord(
                        deadline_id=f"canvas:{course_id}:assignment:{assignment['id']}",
                        course_id=course_ref,
                        type="assignment",
                        title=title,
                        due_at=assignment.get("due_at"),
                        points_possible=assignment.get("points_possible"),
                        url=assignment.get("html_url")
                        or urljoin(
                            self.config.canvas_base_url.rstrip("/") + "/",
                            f"courses/{course_id}/assignments/{assignment['id']}",
                        ),
                        provenance=provenance,
                    )
                )

            for quiz in self._paginate(f"/api/v1/courses/{course_id}/quizzes?per_page=100"):
                title = quiz.get("title") or f"Quiz {quiz.get('id')}"
                if anonymizer:
                    title = anonymizer.title(f"quiz:{quiz.get('id')}", "Quiz")
                deadlines.append(
                    DeadlineRecord(
                        deadline_id=f"canvas:{course_id}:quiz:{quiz['id']}",
                        course_id=course_ref,
                        type="quiz",
                        title=title,
                        due_at=quiz.get("due_at"),
                        time_limit_minutes=quiz.get("time_limit"),
                        url=quiz.get("html_url")
                        or urljoin(
                            self.config.canvas_base_url.rstrip("/") + "/",
                            f"courses/{course_id}/quizzes/{quiz['id']}",
                        ),
                        provenance=provenance,
                    )
                )

            for announcement in self._paginate(
                f"/api/v1/announcements?context_codes[]=course_{course_id}&per_page=20"
            ):
                title = announcement.get("title") or f"Announcement {announcement.get('id')}"
                if anonymizer:
                    title = anonymizer.title(f"announcement:{announcement.get('id')}", "Announcement")
                announcements.append(
                    AnnouncementRecord(
                        announcement_id=f"canvas:{course_id}:announcement:{announcement['id']}",
                        course_id=course_ref,
                        title=title,
                        posted_at=announcement.get("posted_at"),
                        url=announcement.get("html_url"),
                        provenance=provenance,
                    )
                )

        return LearnerContextPatch(
            courses=courses,
            deadlines=sorted(deadlines, key=lambda item: item.due_at or "9999"),
            announcements=sorted(announcements, key=lambda item: item.posted_at or "9999", reverse=True),
            canvas_base_url=self.config.canvas_base_url,
            synced_course_ids=synced_ids,
            last_sync_at=sync_ts,
        )

    def _filter_courses(self, courses_payload: list[dict[str, Any]]) -> list[dict[str, Any]]:
        filtered: list[dict[str, Any]] = []
        for course in courses_payload:
            course_id = str(course.get("id"))
            if self.config.course_id_allowlist and course_id not in self.config.course_id_allowlist:
                continue
            if self.config.term_filter:
                term_name = ((course.get("term") or {}).get("name") or "").lower()
                term_id = str((course.get("term") or {}).get("id") or "")
                needle = self.config.term_filter.lower()
                if needle not in term_name and needle != term_id:
                    continue
            filtered.append(course)
        return filtered

    def _paginate(self, path_or_url: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        next_url = self._absolute_url(path_or_url)
        while next_url:
            payload, headers = self._request(next_url)
            if not isinstance(payload, list):
                raise CanvasAPIError(f"Expected list payload from Canvas, got: {type(payload)!r}")
            results.extend(payload)
            next_url = self._next_link(headers.get("link"))
        return results

    def _absolute_url(self, path_or_url: str) -> str:
        if path_or_url.startswith("http://") or path_or_url.startswith("https://"):
            return path_or_url
        return urljoin(self.config.canvas_base_url.rstrip("/") + "/", path_or_url.lstrip("/"))

    def _request(self, url: str) -> tuple[Any, dict[str, str]]:
        try:
            import httpx  # type: ignore
        except ImportError as exc:  # pragma: no cover - exercised only in missing dependency environments
            raise RuntimeError("httpx is required to fetch Canvas data. Install project dependencies first.") from exc

        headers = {"Authorization": f"Bearer {self.config.canvas_access_token}"}
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            response = client.get(url, headers=headers)
        if response.status_code >= 400:
            raise CanvasAPIError(f"Canvas request failed ({response.status_code}) for {url}")
        return response.json(), dict(response.headers)

    @staticmethod
    def _next_link(link_header: str | None) -> str | None:
        if not link_header:
            return None
        for part in link_header.split(","):
            section = part.strip()
            if 'rel="next"' in section:
                left, _, _ = section.partition(";")
                return left.strip().strip("<>")
        return None
