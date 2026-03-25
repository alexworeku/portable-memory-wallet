"""
Canvas LMS REST API client.

Handles authentication, pagination (Link header), and per-endpoint fetching.
Designed as a thin data layer — returns raw Canvas dicts with no transformation.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class CanvasError(RuntimeError):
    """Raised on Canvas API errors."""


class CanvasAdapter:
    """
    Canvas LMS API client with automatic pagination.

    Usage:
        adapter = CanvasAdapter(
            base_url="https://asu-dev.instructure.com",
            token="12747~...",
        )
        courses = adapter.get_courses()
    """

    def __init__(self, base_url: str, token: str, per_page: int = 50) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.per_page = per_page

    # ------------------------------------------------------------------
    # HTTP primitives
    # ------------------------------------------------------------------

    def _request(self, url: str) -> tuple[Any, str]:
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                link = resp.headers.get("Link") or ""
                return body, link
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise CanvasError(f"Canvas API {exc.code} on {url}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise CanvasError(f"Canvas connection error: {exc.reason}") from exc

    def _download(self, url: str) -> bytes:
        """Download raw bytes from a URL (e.g., file content)."""
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {self.token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except (urllib.error.HTTPError, urllib.error.URLError):
            return b""

    def _get(self, path: str, params: dict[str, Any] | None = None) -> list[dict]:
        """GET all pages for a list endpoint."""
        p: dict[str, Any] = {"per_page": self.per_page}
        if params:
            p.update(params)
        url = f"{self.base_url}/api/v1{path}?{urllib.parse.urlencode(p, doseq=True)}"
        results: list[dict] = []
        while url:
            data, link_header = self._request(url)
            if isinstance(data, list):
                results.extend(data)
            elif isinstance(data, dict):
                return [data]
            else:
                break
            url = _parse_next_link(link_header)
        return results

    def _get_one(self, path: str, params: dict[str, Any] | None = None) -> dict:
        """GET a single-object endpoint."""
        p: dict[str, Any] = {}
        if params:
            p.update(params)
        qs = f"?{urllib.parse.urlencode(p, doseq=True)}" if p else ""
        url = f"{self.base_url}/api/v1{path}{qs}"
        data, _ = self._request(url)
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------
    # Canvas endpoints — courses
    # ------------------------------------------------------------------

    def get_courses(self) -> list[dict]:
        """Active enrolled courses for the token's user."""
        return self._get("/courses", {
            "enrollment_state": "active",
            "include[]": ["term", "total_scores", "current_grading_period_scores"],
        })

    def get_enrollments(self, course_id: str | int) -> list[dict]:
        """The authenticated user's own enrollment in a course."""
        return self._get(f"/courses/{course_id}/enrollments", {
            "type[]": "StudentEnrollment",
            "user_id": "self",
        })

    def get_sections(self, course_id: str | int) -> list[dict]:
        return self._get(f"/courses/{course_id}/sections")

    def get_syllabus(self, course_id: str | int) -> dict:
        """Fetch course details including the syllabus body."""
        return self._get_one(
            f"/courses/{course_id}",
            params={"include[]": ["syllabus_body", "total_scores"]},
        )

    # ------------------------------------------------------------------
    # Modules
    # ------------------------------------------------------------------

    def get_modules(self, course_id: str | int) -> list[dict]:
        """Modules with their items and completion status."""
        return self._get(f"/courses/{course_id}/modules", {
            "include[]": ["items", "content_details"],
        })

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------

    def get_pages(self, course_id: str | int) -> list[dict]:
        return self._get(f"/courses/{course_id}/pages", {
            "sort": "updated_at",
            "order": "desc",
        })

    def get_page_body(self, course_id: str | int, page_url_slug: str) -> dict:
        """Fetch a single page including its full HTML body."""
        return self._get_one(f"/courses/{course_id}/pages/{page_url_slug}")

    # ------------------------------------------------------------------
    # Files
    # ------------------------------------------------------------------

    def get_files(self, course_id: str | int) -> list[dict]:
        return self._get(f"/courses/{course_id}/files")

    def download_file(self, file_url: str) -> bytes:
        """Download file content from a Canvas file URL."""
        return self._download(file_url)

    # ------------------------------------------------------------------
    # Assignments & submissions
    # ------------------------------------------------------------------

    def get_assignments(self, course_id: str | int) -> list[dict]:
        """Assignments including the current user's submission."""
        return self._get(f"/courses/{course_id}/assignments", {
            "include[]": ["submission", "score_statistics"],
            "order_by": "due_at",
        })

    def get_submission_summary(self, course_id: str | int) -> list[dict]:
        """Fetch all submissions for the authenticated user including comments and rubric."""
        return self._get(
            f"/courses/{course_id}/students/submissions",
            params={
                "student_ids[]": "self",
                "include[]": ["assignment", "submission_comments", "rubric_assessment"],
            },
        )

    # ------------------------------------------------------------------
    # Quizzes & quiz questions
    # ------------------------------------------------------------------

    def get_quizzes(self, course_id: str | int) -> list[dict]:
        return self._get(f"/courses/{course_id}/quizzes")

    def get_quiz_submissions(self, course_id: str | int, quiz_id: str | int) -> list[dict]:
        """Fetch all submissions for a quiz."""
        result = self._get_one(
            f"/courses/{course_id}/quizzes/{quiz_id}/submissions",
            params={"include[]": ["submission", "quiz", "user"]},
        )
        # Canvas wraps in quiz_submissions key
        if isinstance(result, dict):
            return result.get("quiz_submissions", [])
        return []

    def get_quiz_submission_questions(
        self, submission_id: str | int, submission_attempt: int = 1
    ) -> list[dict]:
        """Get per-question results for a quiz submission."""
        try:
            result = self._get_one(
                f"/quiz_submissions/{submission_id}/questions",
                params={"attempt": submission_attempt},
            )
            if isinstance(result, dict):
                return result.get("quiz_submission_questions", [])
        except CanvasError:
            pass
        return []

    # ------------------------------------------------------------------
    # Announcements & discussions
    # ------------------------------------------------------------------

    def get_announcements(self, course_id: str | int) -> list[dict]:
        return self._get("/announcements", {
            "context_codes[]": f"course_{course_id}",
            "active_only": "true",
        })

    def get_discussion_topics(self, course_id: str | int) -> list[dict]:
        return self._get(f"/courses/{course_id}/discussion_topics")

    def get_discussion_entries(self, course_id: str | int, topic_id: str | int) -> list[dict]:
        return self._get(f"/courses/{course_id}/discussion_topics/{topic_id}/entries", {
            "include[]": ["replies"],
        })


def _parse_next_link(link_header: str) -> str | None:
    """Parse Canvas pagination Link header and return the 'next' URL if present."""
    if not link_header:
        return None
    for part in link_header.split(","):
        part = part.strip()
        if 'rel="next"' in part:
            url_part = part.split(";")[0].strip()
            if url_part.startswith("<") and url_part.endswith(">"):
                return url_part[1:-1]
    return None
