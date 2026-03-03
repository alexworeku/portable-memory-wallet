from __future__ import annotations

import argparse
from copy import deepcopy
from typing import Any

from app.audit import AuditLogger
from app.canvas_adapter import CanvasAdapter
from app.memory_service import OpenMemoryMemoryService
from app.policy import filter_memory_for_context
from app.schema import (
    LearnerContextPatch,
    LearnerContextSnapshot,
    LearnerEvent,
    ProvenanceInfo,
    WeakTopicRecord,
)
from app.utils import (
    AppConfig,
    ROLE_CHOICES,
    PURPOSE_CHOICES,
    build_prompt_context,
    pretty_json,
    summarize_keys,
    utc_now_iso,
)


def _default_snapshot(config: AppConfig) -> LearnerContextSnapshot:
    return LearnerContextSnapshot(
        learner_id=config.learner_id,
        updated_at=utc_now_iso(),
        profile={
            "timezone": "America/Phoenix",
            "preferred_modality": ["practice_problems", "concise_explanations"],
            "study_block_minutes": 25,
            "accessibility_needs": [],
            "language": "en",
            "provenance": {
                "timezone": {"source": "user", "captured_at": utc_now_iso()},
                "preferred_modality": {"source": "user", "captured_at": utc_now_iso()},
                "study_block_minutes": {"source": "user", "captured_at": utc_now_iso()},
            },
        },
    )


def merge_canvas_patch(snapshot: LearnerContextSnapshot, patch: LearnerContextPatch) -> LearnerContextSnapshot:
    merged = snapshot.model_copy(deep=True)
    merged.updated_at = patch.last_sync_at
    merged.courses = patch.courses
    merged.deadlines = patch.deadlines
    merged.announcements = patch.announcements
    merged.lms.canvas.base_url = patch.canvas_base_url
    merged.lms.canvas.last_sync_at = patch.last_sync_at
    merged.lms.canvas.synced_course_ids = patch.synced_course_ids
    return LearnerContextSnapshot.model_validate(merged.model_dump(mode="json"))


def apply_progress_update(
    snapshot: LearnerContextSnapshot,
    *,
    course_id: str,
    topic: str,
    status: str,
    notes: str | None = None,
) -> LearnerContextSnapshot:
    if status not in {"struggled", "mastered"}:
        raise ValueError("status must be struggled or mastered")
    updated = snapshot.model_copy(deep=True)
    now = utc_now_iso()
    delta = -0.2 if status == "struggled" else 0.2
    topic_key = topic.strip().lower()

    for weak_topic in updated.learning_state.weak_topics:
        if weak_topic.topic.strip().lower() == topic_key and weak_topic.course_id == course_id:
            weak_topic.confidence = min(1.0, max(0.0, round(weak_topic.confidence + delta, 2)))
            weak_topic.last_updated_at = now
            weak_topic.provenance = ProvenanceInfo(source="user", captured_at=now)
            if notes:
                weak_topic.notes = notes
            updated.updated_at = now
            return LearnerContextSnapshot.model_validate(updated.model_dump(mode="json"))

    baseline = 0.5 if status == "mastered" else 0.3
    updated.learning_state.weak_topics.append(
        WeakTopicRecord(
            topic=topic,
            course_id=course_id,
            confidence=min(1.0, max(0.0, baseline)),
            last_updated_at=now,
            provenance=ProvenanceInfo(source="user", captured_at=now),
            notes=notes,
        )
    )
    updated.updated_at = now
    return LearnerContextSnapshot.model_validate(updated.model_dump(mode="json"))


def create_progress_event(
    learner_id: str,
    *,
    course_id: str,
    topic: str,
    status: str,
    notes: str | None = None,
) -> LearnerEvent:
    now = utc_now_iso()
    suffix = now.replace(":", "").replace("-", "")
    payload: dict[str, Any] = {"course_id": course_id, "topic": topic, "status": status}
    if notes:
        payload["notes"] = notes
    return LearnerEvent(
        learner_id=learner_id,
        event_id=f"evt:{suffix}",
        timestamp=now,
        type="progress_update",
        payload=payload,
    )


def _require_snapshot(
    memory_service: OpenMemoryMemoryService,
    config: AppConfig,
) -> LearnerContextSnapshot:
    snapshot = memory_service.memory_get_snapshot(config.learner_id)
    if snapshot is None:
        snapshot = _default_snapshot(config)
    return snapshot


def _simulate_response(question: str, context: str, with_memory: bool) -> str:
    if not with_memory:
        return (
            "Generic answer: start with the most urgent course task, then spend a short block reviewing "
            "your toughest topic. No learner-specific memory was used."
        )
    lines = context.splitlines()
    upcoming = next((line for line in lines if line.startswith("Upcoming:")), "Upcoming: none")
    weak = next((line for line in lines if line.startswith("Weak topics:")), "Weak topics: none")
    return f"Personalized answer: {upcoming} {weak} Suggested next step for '{question}'."


def sync_canvas_command(args: argparse.Namespace, config: AppConfig) -> int:
    audit = AuditLogger(config.audit_log_path)
    memory_service = OpenMemoryMemoryService(config.openmemory_api_url, config.openmemory_api_key)
    try:
        snapshot = _require_snapshot(memory_service, config)
        audit.log(
            action="memory_read",
            learner_id=config.learner_id,
            role="learner",
            purpose="planning",
            keys=summarize_keys(snapshot.model_dump(mode="json")),
        )
        adapter = CanvasAdapter(config, synthetic_mode=args.synthetic)
        patch = adapter.sync()
        merged = merge_canvas_patch(snapshot, patch)
        memory_service.memory_put_snapshot(merged)
        audit.log(
            action="memory_write",
            learner_id=config.learner_id,
            role=None,
            purpose=None,
            keys=["courses", "deadlines", "announcements", "lms.canvas.last_sync_at"],
        )
        print(
            pretty_json(
                {
                    "course_count": len(merged.courses),
                    "deadline_count": len(merged.deadlines),
                    "last_sync_at": merged.lms.canvas.last_sync_at,
                }
            )
        )
        return 0
    finally:
        memory_service.close()


def show_snapshot_command(args: argparse.Namespace, config: AppConfig) -> int:
    if bool(args.role) != bool(args.purpose):
        raise SystemExit("--role and --purpose must be provided together")
    audit = AuditLogger(config.audit_log_path)
    memory_service = OpenMemoryMemoryService(config.openmemory_api_url, config.openmemory_api_key)
    try:
        snapshot = _require_snapshot(memory_service, config)
        raw = snapshot.model_dump(mode="json")
        if args.role and args.purpose:
            payload = filter_memory_for_context(raw, args.role, args.purpose)
            role = args.role
            purpose = args.purpose
        else:
            payload = deepcopy(raw)
            payload.setdefault("lms", {}).setdefault("canvas", {}).pop("base_url", None)
            role = "learner"
            purpose = "general_qna"
        audit.log(
            action="memory_read",
            learner_id=config.learner_id,
            role=role,
            purpose=purpose,
            keys=summarize_keys(payload),
        )
        print(pretty_json(payload))
        return 0
    finally:
        memory_service.close()


def add_progress_command(args: argparse.Namespace, config: AppConfig) -> int:
    audit = AuditLogger(config.audit_log_path)
    memory_service = OpenMemoryMemoryService(config.openmemory_api_url, config.openmemory_api_key)
    try:
        snapshot = _require_snapshot(memory_service, config)
        audit.log(
            action="memory_read",
            learner_id=config.learner_id,
            role="learner",
            purpose="general_qna",
            keys=summarize_keys(snapshot.model_dump(mode="json")),
        )
        event = create_progress_event(
            config.learner_id,
            course_id=args.course,
            topic=args.topic,
            status=args.status,
            notes=args.notes,
        )
        updated = apply_progress_update(
            snapshot,
            course_id=args.course,
            topic=args.topic,
            status=args.status,
            notes=args.notes,
        )
        memory_service.memory_append_event(event)
        memory_service.memory_put_snapshot(updated)
        audit.log(
            action="memory_write",
            learner_id=config.learner_id,
            role="learner",
            purpose="general_qna",
            keys=["learning_state.weak_topics", "events.progress_update"],
        )
        print(
            pretty_json(
                {
                    "event_id": event.event_id,
                    "updated_at": updated.updated_at,
                    "weak_topics": [item.model_dump(mode="json") for item in updated.learning_state.weak_topics],
                }
            )
        )
        return 0
    finally:
        memory_service.close()


def ask_command(args: argparse.Namespace, config: AppConfig) -> int:
    audit = AuditLogger(config.audit_log_path)
    memory_service = OpenMemoryMemoryService(config.openmemory_api_url, config.openmemory_api_key)
    try:
        filtered_snapshot: dict[str, Any] = {}
        if not args.no_memory:
            snapshot = _require_snapshot(memory_service, config)
            filtered_snapshot = filter_memory_for_context(
                snapshot.model_dump(mode="json"),
                args.role,
                args.purpose,
            )
            audit.log(
                action="memory_read",
                learner_id=config.learner_id,
                role=args.role,
                purpose=args.purpose,
                keys=summarize_keys(filtered_snapshot),
            )
        prompt_context = build_prompt_context(filtered_snapshot, args.question, timezone="America/Phoenix")
        response = _simulate_response(args.question, prompt_context, with_memory=not args.no_memory)
        print(
            pretty_json(
                {
                    "used_memory": not args.no_memory,
                    "prompt_context": prompt_context,
                    "response": response,
                }
            )
        )
        return 0
    finally:
        memory_service.close()


def reset_command(config: AppConfig) -> int:
    audit = AuditLogger(config.audit_log_path)
    memory_service = OpenMemoryMemoryService(config.openmemory_api_url, config.openmemory_api_key)
    try:
        memory_service.memory_clear(config.learner_id)
        audit.log(
            action="memory_write",
            learner_id=config.learner_id,
            role="learner",
            purpose="general_qna",
            keys=["namespace_clear"],
        )
        print(pretty_json({"cleared": True, "learner_id": config.learner_id}))
        return 0
    finally:
        memory_service.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Canvas/OpenMemory learner memory demo")
    subparsers = parser.add_subparsers(dest="command", required=True)

    sync_parser = subparsers.add_parser("sync_canvas", help="Fetch Canvas context and store snapshot")
    sync_parser.add_argument("--synthetic", action="store_true", help="Anonymize Canvas titles for demos")

    show_parser = subparsers.add_parser("show_snapshot", help="Print current snapshot")
    show_parser.add_argument("--role", choices=sorted(ROLE_CHOICES))
    show_parser.add_argument("--purpose", choices=sorted(PURPOSE_CHOICES))

    progress_parser = subparsers.add_parser("add_progress", help="Append progress event and update snapshot")
    progress_parser.add_argument("--course", required=True, help="Course ID such as canvas:12345")
    progress_parser.add_argument("--topic", required=True)
    progress_parser.add_argument("--status", required=True, choices=["struggled", "mastered"])
    progress_parser.add_argument("--notes")

    ask_parser = subparsers.add_parser("ask", help="Build prompt with or without learner memory")
    ask_parser.add_argument("--role", required=True, choices=sorted(ROLE_CHOICES))
    ask_parser.add_argument("--purpose", required=True, choices=sorted(PURPOSE_CHOICES))
    ask_parser.add_argument("--question", required=True)
    ask_parser.add_argument("--no-memory", action="store_true")

    subparsers.add_parser("reset", help="Clear learner memory namespace")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = AppConfig.from_env()

    if args.command == "sync_canvas":
        return sync_canvas_command(args, config)
    if args.command == "show_snapshot":
        return show_snapshot_command(args, config)
    if args.command == "add_progress":
        return add_progress_command(args, config)
    if args.command == "ask":
        return ask_command(args, config)
    if args.command == "reset":
        return reset_command(config)
    parser.error(f"Unknown command: {args.command}")
    return 2
