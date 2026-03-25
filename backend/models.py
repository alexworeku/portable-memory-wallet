"""
Pydantic models for the Learner Link API.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Signal / Memory types
# ---------------------------------------------------------------------------

SignalType = Literal[
    "mastery", "gap", "preference", "behavior", "fact", "goal", "feedback", "observation"
]

Durability = Literal["fixed", "persistent", "long", "medium", "short"]

MemorySource = Literal[
    "canvas", "quiz_result", "instructor_feedback",
    "interaction_agent", "external_agent", "manual",
]

MemoryStatus = Literal["active", "superseded", "decayed", "flagged"]

SignalDomain = Literal["academic", "career", "profile", "goals"]


class SignalSubject(BaseModel):
    topic: str
    course_ref: str | None = None
    domain: SignalDomain = "academic"


class MemoryRecord(BaseModel):
    id: UUID
    learner_id: str
    signal_type: SignalType
    subject: SignalSubject
    content: str
    evidence: str | None = None
    confidence: float = 0.5
    durability: Durability = "medium"
    source: MemorySource = "manual"
    status: MemoryStatus = "active"
    tags: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    decayed_at: datetime | None = None
    last_reviewed_at: datetime | None = None


class CreateMemoryRecord(BaseModel):
    signal_type: SignalType
    subject: SignalSubject
    content: str
    evidence: str | None = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    durability: Durability = "medium"
    source: MemorySource = "manual"
    tags: list[str] = Field(default_factory=list)


class UpdateMemoryRecord(BaseModel):
    signal_type: SignalType | None = None
    subject: SignalSubject | None = None
    content: str | None = None
    evidence: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    durability: Durability | None = None
    source: MemorySource | None = None
    status: MemoryStatus | None = None
    tags: list[str] | None = None


# ---------------------------------------------------------------------------
# Canvas document types
# ---------------------------------------------------------------------------

ContentType = Literal[
    "page", "file", "assignment", "announcement",
    "discussion", "syllabus", "quiz", "module_item",
]


class CanvasDocument(BaseModel):
    id: UUID
    learner_id: str
    course_id: str | None
    course_name: str | None
    module_id: str | None
    module_name: str | None
    content_type: str
    file_type: str | None
    title: str
    canvas_url: str | None
    content_hash: str | None
    word_count: int
    created_at: datetime
    updated_at: datetime


class CanvasAssessment(BaseModel):
    id: UUID
    learner_id: str
    course_id: str
    course_name: str | None
    assignment_id: str
    assignment_title: str | None
    assessment_type: str
    score: float | None
    points_possible: float | None
    percentage: float | None
    letter_grade: str | None
    is_late: bool
    is_missing: bool
    instructor_feedback: str | None
    submitted_at: datetime | None
    graded_at: datetime | None


# ---------------------------------------------------------------------------
# Integration grant types
# ---------------------------------------------------------------------------

class IntegrationGrant(BaseModel):
    id: UUID
    user_id: str
    client_id: str
    app_name: str | None
    scopes: list[str]
    app_access_profile: dict[str, Any]
    cedar_permissions: dict[str, Any]
    enabled: bool
    last_memory_access_at: datetime | None
    access_expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UpdateGrant(BaseModel):
    enabled: bool | None = None
    cedar_permissions: dict[str, Any] | None = None
    access_expires_at: datetime | None = None
    app_access_profile: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Chat types
# ---------------------------------------------------------------------------

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    # Single-turn format: { message, history }
    message: str = ""
    history: list[ChatMessage] = Field(default_factory=list)
    # Multi-turn format: { messages: [{role, content}, ...] }
    messages: list[ChatMessage] = Field(default_factory=list)
    use_memory: bool = True
    session_id: str | None = None


# ---------------------------------------------------------------------------
# Signal queue
# ---------------------------------------------------------------------------

class QueuedSignal(BaseModel):
    learner_id: str
    source_event: Literal["canvas_sync", "chat_session", "mcp_write"]
    source_content: str
    source_metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

class SearchResult(BaseModel):
    source: Literal["canvas_chunk", "quiz_question", "memory"]
    id: str
    score: float
    text: str
    title: str | None = None
    course_name: str | None = None
    content_type: str | None = None
    signal_type: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
