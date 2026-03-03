from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.utils import (
    PURPOSE_CHOICES,
    ROLE_CHOICES,
    deadline_is_exam_prep,
    deadline_sort_key,
    is_deadline_within_days,
    utc_now,
)


def _deadline_window(deadlines: list[dict[str, Any]], days: int, max_deadlines: int) -> list[dict[str, Any]]:
    now = utc_now()
    filtered = [item for item in deadlines if is_deadline_within_days(item, days, now=now)]
    return sorted(filtered, key=deadline_sort_key)[:max_deadlines]


def _purpose_filter(
    deadlines: list[dict[str, Any]],
    learning_state: dict[str, Any],
    purpose: str,
    max_deadlines: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if purpose == "general_qna":
        return [], {}

    now = utc_now()
    filtered_state = deepcopy(learning_state)

    if purpose == "exam_prep":
        filtered_deadlines = [item for item in deadlines if deadline_is_exam_prep(item)]
        filtered_deadlines = [item for item in filtered_deadlines if is_deadline_within_days(item, 14, now=now)]
        filtered_state = {
            "weak_topics": filtered_state.get("weak_topics", []),
            "active_goals": filtered_state.get("active_goals", [])[:2],
        }
        return sorted(filtered_deadlines, key=deadline_sort_key)[:max_deadlines], filtered_state

    if purpose == "assignment_help":
        assignments = [item for item in deadlines if item.get("type") == "assignment"]
        quizzes = [
            item for item in deadlines if item.get("type") == "quiz" and is_deadline_within_days(item, 3, now=now)
        ]
        combined = sorted(assignments + quizzes, key=deadline_sort_key)
        return combined[:max_deadlines], filtered_state

    if purpose == "planning":
        return _deadline_window(deadlines, days=14, max_deadlines=max_deadlines), filtered_state

    return sorted(deadlines, key=deadline_sort_key)[:max_deadlines], filtered_state


def filter_memory_for_context(
    snapshot: dict[str, Any],
    role: str,
    purpose: str,
    max_deadlines: int = 10,
) -> dict[str, Any]:
    if role not in ROLE_CHOICES:
        raise ValueError(f"Unsupported role: {role}")
    if purpose not in PURPOSE_CHOICES:
        raise ValueError(f"Unsupported purpose: {purpose}")

    snapshot_copy = deepcopy(snapshot)
    deadlines = snapshot_copy.get("deadlines", [])
    learning_state = snapshot_copy.get("learning_state", {})

    filtered_deadlines, filtered_state = _purpose_filter(deadlines, learning_state, purpose, max_deadlines)

    if role == "learner":
        learner_view = deepcopy(snapshot_copy)
        learner_view["deadlines"] = filtered_deadlines if purpose != "general_qna" else []
        learner_view["learning_state"] = filtered_state if purpose != "general_qna" else {}
        learner_view.setdefault("lms", {}).setdefault("canvas", {}).pop("base_url", None)
        return learner_view

    if role == "tutor":
        profile = snapshot_copy.get("profile", {})
        tutor_profile = {"preferred_modality": profile.get("preferred_modality", [])}
        if purpose in {"planning", "assignment_help", "exam_prep"}:
            tutor_profile["study_block_minutes"] = profile.get("study_block_minutes")
        if profile.get("timezone"):
            tutor_profile["timezone"] = profile.get("timezone")
        result = {
            "schema_version": snapshot_copy.get("schema_version"),
            "learner_id": snapshot_copy.get("learner_id"),
            "updated_at": snapshot_copy.get("updated_at"),
            "profile": tutor_profile,
            "courses": snapshot_copy.get("courses", []),
            "deadlines": _deadline_window(filtered_deadlines, 14, max_deadlines)
            if purpose != "general_qna"
            else [],
            "learning_state": filtered_state if purpose != "general_qna" else {},
        }
        return result

    announcements = []
    for item in snapshot_copy.get("announcements", []):
        announcements.append(
            {
                "announcement_id": item.get("announcement_id"),
                "course_id": item.get("course_id"),
                "title": item.get("title"),
                "posted_at": item.get("posted_at"),
            }
        )

    advisor_state = {
        "active_goals": snapshot_copy.get("learning_state", {}).get("active_goals", [])[:2],
    }
    return {
        "schema_version": snapshot_copy.get("schema_version"),
        "learner_id": snapshot_copy.get("learner_id"),
        "updated_at": snapshot_copy.get("updated_at"),
        "courses": snapshot_copy.get("courses", []),
        "deadlines": _deadline_window(filtered_deadlines, 14, max_deadlines)
        if purpose != "general_qna"
        else [],
        "announcements": announcements if purpose != "general_qna" else [],
        "learning_state": advisor_state,
    }
