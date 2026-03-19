from __future__ import annotations

from typing import Literal

# ---------------------------------------------------------------------------
# Legacy alias — kept so cedar_auth.py continues to import without changes
# ---------------------------------------------------------------------------

MemoryBucketName = str  # was: Literal["profile", "goals", ...]


# ---------------------------------------------------------------------------
# Domain constants
# ---------------------------------------------------------------------------

DOMAIN_ACADEMIC      = "academic"
DOMAIN_CAREER        = "career"
DOMAIN_PROFILE       = "profile"
DOMAIN_GOALS         = "goals"
DOMAIN_INTERACTIONS  = "interactions"

ALL_DOMAINS: frozenset[str] = frozenset({
    DOMAIN_ACADEMIC,
    DOMAIN_CAREER,
    DOMAIN_PROFILE,
    DOMAIN_GOALS,
    DOMAIN_INTERACTIONS,
})


# ---------------------------------------------------------------------------
# Schema types by domain
# ---------------------------------------------------------------------------

SCHEMA_TYPES_BY_DOMAIN: dict[str, list[str]] = {
    DOMAIN_ACADEMIC: [
        "course_enrollment",
        "course_schema",
        "knowledge_gap",
        "concept_mastery",
        "assessment_result",
        "study_session",
        "assignment_deadline",
    ],
    DOMAIN_CAREER: [
        "career_interest",
        "skill",
        "work_experience",
        "job_application",
        "saved_opportunity",
    ],
    DOMAIN_PROFILE: [
        "identity",
        "learning_preference",
        "background",
    ],
    DOMAIN_GOALS: [
        "learning_goal",
        "career_goal",
        "milestone",
    ],
    DOMAIN_INTERACTIONS: [
        "session_summary",
        "agent_observation",
    ],
}

ALL_SCHEMA_TYPES: frozenset[str] = frozenset(
    st for types in SCHEMA_TYPES_BY_DOMAIN.values() for st in types
)

# Reverse mapping: schema_type -> domain
_SCHEMA_TYPE_TO_DOMAIN: dict[str, str] = {
    st: domain
    for domain, types in SCHEMA_TYPES_BY_DOMAIN.items()
    for st in types
}


# ---------------------------------------------------------------------------
# Source constants
# ---------------------------------------------------------------------------

SOURCE_CANVAS   = "canvas"
SOURCE_LMS_AGENT = "lms-agent"
SOURCE_CHAT     = "chat"
SOURCE_STUDENT  = "student"
SOURCE_AGENT    = "agent"
SOURCE_MANUAL   = "manual"


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------

def domain_for_schema_type(schema_type: str) -> str | None:
    """Return the domain for a given schema_type, or None if unknown."""
    return _SCHEMA_TYPE_TO_DOMAIN.get(schema_type)


def validate_domain(domain: str) -> None:
    """Raise ValueError if domain is not one of the known domains."""
    if domain not in ALL_DOMAINS:
        raise ValueError(
            f"Unknown domain {domain!r}. Valid domains: {sorted(ALL_DOMAINS)}"
        )


def validate_schema_type(schema_type: str, domain: str | None = None) -> None:
    """
    Raise ValueError if schema_type is unknown or does not belong to domain.
    If domain is None, only checks global membership.
    """
    if schema_type not in ALL_SCHEMA_TYPES:
        raise ValueError(
            f"Unknown schema_type {schema_type!r}. "
            f"Valid types: {sorted(ALL_SCHEMA_TYPES)}"
        )
    if domain is not None:
        valid_for_domain = SCHEMA_TYPES_BY_DOMAIN.get(domain, [])
        if schema_type not in valid_for_domain:
            raise ValueError(
                f"schema_type {schema_type!r} is not valid for domain {domain!r}. "
                f"Valid types for {domain!r}: {valid_for_domain}"
            )


# ---------------------------------------------------------------------------
# Summary templates
# ---------------------------------------------------------------------------

class _SafeFormatMap(dict):
    """dict subclass that returns {key} for missing keys (safe .format_map)."""
    def __missing__(self, key: str) -> str:
        return f"{{{key}}}"


_SUMMARY_TEMPLATES: dict[str, str] = {
    "course_enrollment":   "Enrolled in {course_name} ({course_code}), term: {term}.",
    "course_schema":       "{course_name} covers topics: {topics}.",
    "knowledge_gap":       "Knowledge gap in {course_name}: {topic}. Evidence: {evidence}.",
    "concept_mastery":     "Mastered {concept} in {course_name} with {score_percentage}% score.",
    "assessment_result":   "Scored {percentage}% on {assignment_name} in {course_name}.",
    "study_session":       "Study session for {course_name} on {topics}.",
    "assignment_deadline": "{assignment_name} due {due_date} in {course_name}.",
    "career_interest":     "Career interest in {field}: {description}.",
    "skill":               "Skill: {name} (level: {level}).",
    "work_experience":     "Work experience at {company} as {role}.",
    "job_application":     "Applied to {role} at {company} on {applied_date}.",
    "saved_opportunity":   "Saved opportunity: {title} at {company}.",
    "identity":            "Student: {name}, {program} at {institution}.",
    "learning_preference": "Prefers {preference_type}: {description}.",
    "background":          "Background: {summary}.",
    "learning_goal":       "Learning goal: {goal}.",
    "career_goal":         "Career goal: {goal}.",
    "milestone":           "Milestone: {title}.",
    "session_summary":     "Discussed {topics} — key insights: {insights}.",
    "agent_observation":   "Agent observed: {observation}.",
}


def build_summary(schema_type: str, structured: dict, title: str) -> str:
    """
    Build a human-readable summary string for a record.
    Falls back to title or a generic string if no template matches.
    """
    template = _SUMMARY_TEMPLATES.get(schema_type)
    if template:
        # Flatten nested lists to comma-separated strings
        flat: dict[str, str] = {}
        for k, v in structured.items():
            if isinstance(v, list):
                flat[k] = ", ".join(str(i) for i in v)
            else:
                flat[k] = str(v) if v is not None else ""
        try:
            return template.format_map(_SafeFormatMap(flat))
        except Exception:
            pass
    if title:
        return title
    return f"{schema_type.replace('_', ' ').title()} record."
