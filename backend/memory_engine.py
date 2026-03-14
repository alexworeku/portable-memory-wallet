"""
Human Memory Engine — models learner memory using cognitive science principles.

Key concepts:
  - Ebbinghaus Forgetting Curve: memory strength decays exponentially over time
  - Spaced Repetition: each recall strengthens and slows future decay
  - Consolidation: memories move through working → short_term → long_term → dormant
  - Salience: emotionally/contextually important memories decay slower
  - Memory nature: episodic (events), semantic (facts), procedural (skills)
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any


# ── Decay rates per bucket (λ in e^(-λt), per day) ─────────────────────────
# Higher λ = faster forgetting. Based on typical human memory research for
# different memory types.
BUCKET_DECAY_RATES: dict[str, float] = {
    "profile":        0.02,    # stable: personal identity rarely changes
    "goals":          0.05,    # slow: goals shift gradually
    "progress":       0.15,    # moderate: in-flight work fades quickly
    "performance":    0.20,    # moderate-fast: specific grades fade
    "knowledge_gaps": 0.08,    # slow: gaps persist until resolved
    "mastery":        0.03,    # very slow: mastered knowledge is durable
    "preferences":    0.03,    # very slow: habits are stable
    "schedule":       0.40,    # fast: calendar events fade once past
}

DEFAULT_DECAY_RATE = 0.10

# ── Memory nature by bucket ─────────────────────────────────────────────────
BUCKET_MEMORY_NATURE: dict[str, str] = {
    "profile":        "semantic",
    "goals":          "semantic",
    "progress":       "episodic",
    "performance":    "episodic",
    "knowledge_gaps": "semantic",
    "mastery":        "semantic",
    "preferences":    "procedural",
    "schedule":       "episodic",
}

# ── Salience base by bucket ─────────────────────────────────────────────────
BUCKET_SALIENCE: dict[str, float] = {
    "profile":        0.70,
    "goals":          0.80,
    "progress":       0.50,
    "performance":    0.60,
    "knowledge_gaps": 0.75,
    "mastery":        0.70,
    "preferences":    0.55,
    "schedule":       0.50,
}

# Emotional keywords — negative struggles and positive achievements both raise salience
_HIGH_SALIENCE_WORDS = frozenset({
    # Struggle / difficulty
    "failed", "failing", "fail", "struggling", "struggle", "confused",
    "confusing", "missed", "late", "overdue", "behind", "lost",
    # Achievement / positive
    "aced", "perfect", "excellent", "mastered", "distinction",
    "graduated", "completed", "finished", "passed",
    # Urgency
    "important", "critical", "urgent", "deadline", "exam", "final",
    "midterm", "quiz", "test", "due",
})

# Reinforcement bonus per recall (additive to current effective strength)
RECALL_REINFORCEMENT = 0.20

# Minimum decay rate floor (memories never become 100% permanent)
MIN_DECAY_RATE = 0.005

# Dormancy threshold — below this strength, memory is considered forgotten
DORMANT_THRESHOLD = 0.15

# At-risk threshold — memories approaching forgetting
AT_RISK_THRESHOLD = 0.35


# ── Core functions ───────────────────────────────────────────────────────────

def decay_rate_for_bucket(bucket: str) -> float:
    """Return the initial decay rate for a memory in the given bucket."""
    return BUCKET_DECAY_RATES.get(bucket, DEFAULT_DECAY_RATE)


def memory_nature_for_bucket(bucket: str) -> str:
    """Return the memory nature (episodic/semantic/procedural) for a bucket."""
    return BUCKET_MEMORY_NATURE.get(bucket, "semantic")


def compute_salience(content: str, bucket: str, source: str) -> float:
    """
    Compute memory salience (0.0–1.0). Higher salience = slower decay.

    Factors:
    - Base salience from bucket type
    - Emotional/urgency keywords in content
    - Manual entries are slightly more salient (user chose to save it)
    """
    base = BUCKET_SALIENCE.get(bucket, 0.5)
    words = set(content.lower().split())
    if words & _HIGH_SALIENCE_WORDS:
        base = min(1.0, base + 0.15)
    if source == "manual":
        base = min(1.0, base + 0.10)  # user explicitly chose to save this
    return round(base, 3)


def effective_strength(
    base_strength: float,
    decay_rate: float,
    salience: float,
    last_recalled_at: datetime,
    now: datetime,
) -> float:
    """
    Compute current effective memory strength using the Ebbinghaus forgetting curve.

    Formula: S(t) = base_strength * e^(-λ_adjusted * t)

    where:
      t             = days since last reinforcement
      λ_adjusted    = decay_rate * (1 - 0.5 * salience)
                      (salience reduces effective decay; important things stick longer)

    Returns a value in [0.0, 1.0].
    """
    delta_days = max(0.0, (now - last_recalled_at).total_seconds() / 86400.0)
    adjusted_decay = decay_rate * (1.0 - 0.5 * salience)
    strength = base_strength * math.exp(-adjusted_decay * delta_days)
    return max(0.0, min(1.0, round(strength, 4)))


def consolidation_state(
    recall_count: int,
    strength: float,
    created_at: datetime,
    now: datetime,
) -> str:
    """
    Determine the memory's consolidation state.

    States mirror biological memory consolidation:
      working    → just encoded, fragile (< 1 day old, never recalled)
      short_term → accessed but not yet consolidated (< 7 days, < 3 recalls)
      long_term  → well-consolidated, durable memory
      dormant    → essentially forgotten; strength below threshold
    """
    if strength < DORMANT_THRESHOLD:
        return "dormant"
    age_days = max(0.0, (now - created_at).total_seconds() / 86400.0)
    if recall_count == 0 and age_days < 1.0:
        return "working"
    if recall_count < 3 and age_days < 7.0:
        return "short_term"
    return "long_term"


def reinforce(
    base_strength: float,
    decay_rate: float,
    salience: float,
    last_recalled_at: datetime,
    now: datetime,
) -> tuple[float, float]:
    """
    Strengthen a memory on retrieval — spaced repetition effect.

    Each recall:
      1. Computes current effective strength (applying decay since last recall)
      2. Adds a reinforcement bonus (0.20) to produce new base strength
      3. Reduces decay rate by 15% (memory becomes progressively more durable)

    Returns (new_base_strength, new_decay_rate).
    """
    current = effective_strength(base_strength, decay_rate, salience, last_recalled_at, now)
    new_strength = min(1.0, current + RECALL_REINFORCEMENT)
    new_decay = max(MIN_DECAY_RATE, decay_rate * 0.85)
    return round(new_strength, 4), round(new_decay, 6)


def strength_label(strength: float) -> str:
    """Human-readable label for current memory strength."""
    if strength >= 0.80:
        return "strong"
    if strength >= 0.50:
        return "moderate"
    if strength >= 0.35:
        return "fading"
    if strength >= 0.15:
        return "weak"
    return "dormant"


def strength_color(strength: float) -> str:
    """CSS color class for strength visualization."""
    if strength >= 0.80:
        return "strength-strong"
    if strength >= 0.50:
        return "strength-moderate"
    if strength >= 0.35:
        return "strength-fading"
    if strength >= 0.15:
        return "strength-weak"
    return "strength-dormant"


def days_until_dormant(
    base_strength: float,
    decay_rate: float,
    salience: float,
    last_recalled_at: datetime,
    now: datetime,
) -> float | None:
    """
    Estimate how many days until this memory falls below the dormant threshold.
    Returns None if the memory is already dormant.
    """
    current = effective_strength(base_strength, decay_rate, salience, last_recalled_at, now)
    if current < DORMANT_THRESHOLD:
        return None  # already dormant
    adjusted_decay = decay_rate * (1.0 - 0.5 * salience)
    if adjusted_decay <= 0:
        return None  # effectively permanent
    # Solve: DORMANT_THRESHOLD = current * e^(-adjusted_decay * t)
    # t = -ln(DORMANT_THRESHOLD / current) / adjusted_decay
    try:
        t = -math.log(DORMANT_THRESHOLD / current) / adjusted_decay
        return round(max(0.0, t), 1)
    except (ValueError, ZeroDivisionError):
        return None


def predict_forgetting_curve(
    base_strength: float,
    decay_rate: float,
    salience: float,
    last_recalled_at: datetime,
    now: datetime,
    days: int = 30,
) -> list[dict[str, Any]]:
    """
    Predict memory strength over the next `days` days.
    Returns a list of {day, strength, label} dicts for charting.
    """
    result = []
    for d in range(0, days + 1):
        future = now + timedelta(days=d)
        s = effective_strength(base_strength, decay_rate, salience, last_recalled_at, future)
        result.append({
            "day": d,
            "strength": s,
            "label": strength_label(s),
        })
    return result


def memory_health_score(memories: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """
    Compute an aggregate memory health score from a list of memory records.

    Each record must have: base_strength, decay_rate, salience, last_recalled_at, created_at, recall_count.
    Returns overall health metrics.
    """
    if not memories:
        return {
            "overall_score": 0.0,
            "total": 0,
            "strong": 0,
            "moderate": 0,
            "fading": 0,
            "weak": 0,
            "dormant": 0,
            "at_risk": 0,
            "avg_strength": 0.0,
            "avg_recall_count": 0.0,
        }

    strengths = []
    counts: dict[str, int] = {"strong": 0, "moderate": 0, "fading": 0, "weak": 0, "dormant": 0}
    at_risk = 0
    total_recall = 0

    for m in memories:
        s = effective_strength(
            float(m.get("base_strength") or 1.0),
            float(m.get("decay_rate") or DEFAULT_DECAY_RATE),
            float(m.get("salience") or 0.5),
            _parse_dt(m.get("last_recalled_at")) or now,
            now,
        )
        strengths.append(s)
        label = strength_label(s)
        counts[label] = counts.get(label, 0) + 1
        if AT_RISK_THRESHOLD > s >= DORMANT_THRESHOLD:
            at_risk += 1
        total_recall += int(m.get("recall_count") or 0)

    avg_strength = sum(strengths) / len(strengths)
    overall_score = round(avg_strength * 100, 1)

    return {
        "overall_score": overall_score,
        "total": len(memories),
        "strong": counts.get("strong", 0),
        "moderate": counts.get("moderate", 0),
        "fading": counts.get("fading", 0),
        "weak": counts.get("weak", 0),
        "dormant": counts.get("dormant", 0),
        "at_risk": at_risk,
        "avg_strength": round(avg_strength, 3),
        "avg_recall_count": round(total_recall / len(memories), 1),
    }


def _parse_dt(value: Any) -> datetime | None:
    """Parse a datetime string or object into a timezone-aware datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            from datetime import timezone
            return value.replace(tzinfo=timezone.utc)
        return value
    if isinstance(value, str):
        from datetime import timezone
        text = value.strip()
        if not text:
            return None
        # Try common formats
        for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z",
                    "%Y-%m-%d %H:%M:%S.%f%z", "%Y-%m-%d %H:%M:%S%z",
                    "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                dt = datetime.strptime(text[:26], fmt[:len(fmt)])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except ValueError:
                continue
        # Last resort: strip trailing timezone info
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            return None
    return None
