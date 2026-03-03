from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any


ROLE_CHOICES = {"learner", "tutor", "advisor"}
PURPOSE_CHOICES = {"exam_prep", "assignment_help", "planning", "general_qna"}
EXAM_PREP_KEYWORDS = ("exam", "quiz", "midterm", "final", "review", "test")


def utc_now() -> datetime:
    return datetime.now(UTC)


def isoformat_utc(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        parsed = value.strip()
        if not parsed:
            return None
        parsed = parsed.replace("Z", "+00:00")
        dt = datetime.fromisoformat(parsed)
    else:
        dt = value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def utc_now_iso() -> str:
    return isoformat_utc(utc_now()) or ""


def compact_json(payload: Any) -> str:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True, sort_keys=True)


def pretty_json(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=True, sort_keys=True)


def csv_set(value: str | None) -> set[str]:
    if not value:
        return set()
    return {item.strip() for item in value.split(",") if item.strip()}


def truncate_text(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)].rstrip() + "..."


def deadline_sort_key(item: dict[str, Any]) -> tuple[bool, datetime]:
    due = parse_iso_utc(item.get("due_at"))
    return (due is None, due or datetime.max.replace(tzinfo=UTC))


def is_deadline_within_days(item: dict[str, Any], days: int, now: datetime | None = None) -> bool:
    due = parse_iso_utc(item.get("due_at"))
    if due is None:
        return False
    current = now or utc_now()
    return due <= current + timedelta(days=days)


def deadline_is_exam_prep(item: dict[str, Any]) -> bool:
    if item.get("type") == "quiz":
        return True
    title = (item.get("title") or "").lower()
    return any(keyword in title for keyword in EXAM_PREP_KEYWORDS)


def summarize_keys(payload: Any, prefix: str = "") -> list[str]:
    if isinstance(payload, dict):
        keys: list[str] = []
        for key, value in payload.items():
            next_prefix = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict) and value:
                keys.extend(summarize_keys(value, next_prefix))
            else:
                keys.append(next_prefix)
        return keys
    return [prefix] if prefix else []


@dataclass(slots=True)
class AppConfig:
    canvas_base_url: str | None
    canvas_access_token: str | None
    learner_id: str
    openmemory_api_url: str | None
    openmemory_api_key: str | None
    term_filter: str | None
    course_id_allowlist: set[str]
    audit_log_path: str

    @classmethod
    def from_env(cls) -> "AppConfig":
        learner_id = os.getenv("LEARNER_ID", "asu_demo_user_001")
        return cls(
            canvas_base_url=os.getenv("CANVAS_BASE_URL"),
            canvas_access_token=os.getenv("CANVAS_ACCESS_TOKEN"),
            learner_id=learner_id,
            openmemory_api_url=os.getenv("OPENMEMORY_API_URL", "http://localhost:8765"),
            openmemory_api_key=os.getenv("OPENMEMORY_API_KEY"),
            term_filter=os.getenv("TERM_FILTER"),
            course_id_allowlist=csv_set(os.getenv("COURSE_ID_ALLOWLIST")),
            audit_log_path=os.getenv("AUDIT_LOG_PATH", "./audit.log.jsonl"),
        )


class SyntheticAnonymizer:
    def __init__(self) -> None:
        self._course_names: dict[str, str] = {}
        self._course_codes: dict[str, str] = {}
        self._people: dict[str, str] = {}
        self._titles: dict[str, str] = {}

    def course_name(self, course_id: str, original: str) -> str:
        return self._course_names.setdefault(course_id, f"Course {len(self._course_names) + 1:02d}")

    def course_code(self, course_id: str, original: str) -> str:
        return self._course_codes.setdefault(course_id, f"COURSE{len(self._course_codes) + 1:02d}")

    def person(self, name: str) -> str:
        token = re.sub(r"\s+", " ", name.strip())
        return self._people.setdefault(token, f"Instructor {len(self._people) + 1:02d}")

    def title(self, key: str, prefix: str) -> str:
        return self._titles.setdefault(key, f"{prefix} {len(self._titles) + 1:02d}")


def build_prompt_context(
    filtered_snapshot: dict[str, Any],
    question: str,
    timezone: str | None = None,
    char_limit: int = 1500,
) -> str:
    lines: list[str] = []
    now_label = utc_now_iso()
    tz_label = timezone or filtered_snapshot.get("profile", {}).get("timezone") or "UTC"
    lines.append(f"Today: {now_label} ({tz_label})")

    courses = filtered_snapshot.get("courses") or []
    if courses:
        course_bits = [
            f"{course.get('code') or 'COURSE'} {course.get('name') or ''}".strip()
            for course in courses[:6]
        ]
        lines.append("Courses: " + "; ".join(course_bits))

    deadlines = filtered_snapshot.get("deadlines") or []
    if deadlines:
        deadline_bits = []
        for item in deadlines[:10]:
            deadline_bits.append(
                f"{item.get('title')} ({item.get('course_id')}, due {item.get('due_at')})"
            )
        lines.append("Upcoming: " + "; ".join(deadline_bits))

    profile = filtered_snapshot.get("profile") or {}
    preferences: list[str] = []
    if profile.get("study_block_minutes"):
        preferences.append(f"{profile['study_block_minutes']}-minute blocks")
    if profile.get("preferred_modality"):
        preferences.append("modality=" + ",".join(profile["preferred_modality"]))
    if preferences:
        lines.append("Preferences: " + "; ".join(preferences))

    learning_state = filtered_snapshot.get("learning_state") or {}
    weak_topics = learning_state.get("weak_topics") or []
    if weak_topics:
        weak_bits = []
        for item in weak_topics[:3]:
            weak_bits.append(f"{item.get('topic')} ({item.get('confidence')})")
        lines.append("Weak topics: " + "; ".join(weak_bits))

    goals = learning_state.get("active_goals") or []
    if goals:
        goal_bits = [goal.get("text", "") for goal in goals[:2]]
        lines.append("Goals: " + "; ".join(goal_bits))

    lines.append("Question: " + question)
    context = "\n".join(lines)
    return truncate_text(context, char_limit)


def clone_payload(payload: Any) -> Any:
    return deepcopy(payload)
