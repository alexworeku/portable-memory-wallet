from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.utils import isoformat_utc


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProvenanceInfo(StrictModel):
    source: str
    captured_at: str

    @field_validator("captured_at", mode="before")
    @classmethod
    def _normalize_captured_at(cls, value: Any) -> str:
        normalized = isoformat_utc(value)
        if normalized is None:
            raise ValueError("captured_at is required")
        return normalized


class Profile(StrictModel):
    timezone: str = "America/Phoenix"
    preferred_modality: list[str] = Field(default_factory=list)
    study_block_minutes: int | None = None
    accessibility_needs: list[str] = Field(default_factory=list)
    language: str = "en"
    provenance: dict[str, ProvenanceInfo] = Field(default_factory=dict)


class CanvasState(StrictModel):
    base_url: str | None = None
    last_sync_at: str | None = None
    synced_course_ids: list[int] = Field(default_factory=list)

    @field_validator("last_sync_at", mode="before")
    @classmethod
    def _normalize_last_sync_at(cls, value: Any) -> str | None:
        return isoformat_utc(value)


class LMSState(StrictModel):
    canvas: CanvasState = Field(default_factory=CanvasState)


class CourseRecord(StrictModel):
    course_id: str
    name: str
    code: str | None = None
    term: str | None = None
    instructors: list[str] = Field(default_factory=list)
    provenance: ProvenanceInfo


class DeadlineRecord(StrictModel):
    deadline_id: str
    course_id: str
    type: Literal["assignment", "quiz"]
    title: str
    due_at: str | None = None
    points_possible: float | None = None
    time_limit_minutes: int | None = None
    url: str | None = None
    provenance: ProvenanceInfo

    @field_validator("due_at", mode="before")
    @classmethod
    def _normalize_due_at(cls, value: Any) -> str | None:
        return isoformat_utc(value)


class AnnouncementRecord(StrictModel):
    announcement_id: str
    course_id: str
    title: str
    posted_at: str | None = None
    url: str | None = None
    provenance: ProvenanceInfo

    @field_validator("posted_at", mode="before")
    @classmethod
    def _normalize_posted_at(cls, value: Any) -> str | None:
        return isoformat_utc(value)


class GoalRecord(StrictModel):
    goal_id: str
    text: str
    course_id: str | None = None
    target_date: str | None = None
    provenance: ProvenanceInfo

    @field_validator("target_date", mode="before")
    @classmethod
    def _normalize_target_date(cls, value: Any) -> str | None:
        return isoformat_utc(value)


class WeakTopicRecord(StrictModel):
    topic: str
    course_id: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    last_updated_at: str
    provenance: ProvenanceInfo
    notes: str | None = None

    @field_validator("last_updated_at", mode="before")
    @classmethod
    def _normalize_last_updated_at(cls, value: Any) -> str:
        normalized = isoformat_utc(value)
        if normalized is None:
            raise ValueError("last_updated_at is required")
        return normalized


class LearningState(StrictModel):
    active_goals: list[GoalRecord] = Field(default_factory=list)
    weak_topics: list[WeakTopicRecord] = Field(default_factory=list)


class LearnerContextSnapshot(StrictModel):
    schema_version: Literal["LearnerContext.v0.1"] = "LearnerContext.v0.1"
    learner_id: str
    updated_at: str
    profile: Profile = Field(default_factory=Profile)
    lms: LMSState = Field(default_factory=LMSState)
    courses: list[CourseRecord] = Field(default_factory=list)
    deadlines: list[DeadlineRecord] = Field(default_factory=list)
    announcements: list[AnnouncementRecord] = Field(default_factory=list)
    learning_state: LearningState = Field(default_factory=LearningState)

    @field_validator("updated_at", mode="before")
    @classmethod
    def _normalize_updated_at(cls, value: Any) -> str:
        normalized = isoformat_utc(value)
        if normalized is None:
            raise ValueError("updated_at is required")
        return normalized


class LearnerEvent(StrictModel):
    schema_version: Literal["LearnerEvent.v0.1"] = "LearnerEvent.v0.1"
    learner_id: str
    event_id: str
    timestamp: str
    type: Literal["progress_update"]
    payload: dict[str, Any]

    @field_validator("timestamp", mode="before")
    @classmethod
    def _normalize_timestamp(cls, value: Any) -> str:
        normalized = isoformat_utc(value)
        if normalized is None:
            raise ValueError("timestamp is required")
        return normalized


class LearnerContextPatch(StrictModel):
    courses: list[CourseRecord] = Field(default_factory=list)
    deadlines: list[DeadlineRecord] = Field(default_factory=list)
    announcements: list[AnnouncementRecord] = Field(default_factory=list)
    canvas_base_url: str
    synced_course_ids: list[int] = Field(default_factory=list)
    last_sync_at: str

    @field_validator("last_sync_at", mode="before")
    @classmethod
    def _normalize_last_sync_at(cls, value: Any) -> str:
        normalized = isoformat_utc(value)
        if normalized is None:
            raise ValueError("last_sync_at is required")
        return normalized
