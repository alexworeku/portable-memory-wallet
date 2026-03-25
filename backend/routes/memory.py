"""
FastAPI router for memory signal records.
Prefix: /api/memory
"""
from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from backend import db
from backend.models import CreateMemoryRecord, UpdateMemoryRecord
from backend.runtime import get_runtime
from backend.services.embeddings import get_embedding

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/memory", tags=["memory"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _learner_id() -> str:
    return get_runtime().learner_id


_MEMORY_COLS = (
    "id, learner_id, signal_type, subject, content, evidence, "
    "confidence, durability, source, status, tags, "
    "created_at, updated_at, decayed_at, last_reviewed_at"
)


def _row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    """Normalise a memory_records row for JSON serialisation."""
    if row is None:
        return {}
    result = dict(row)
    # Drop embedding — numpy array, not serialisable
    result.pop("embedding", None)
    # Parse JSONB if returned as string
    for field in ("subject",):
        if isinstance(result.get(field), str):
            try:
                result[field] = json.loads(result[field])
            except (json.JSONDecodeError, TypeError):
                pass
    # Convert UUID / datetime to str
    for k, v in list(result.items()):
        if hasattr(v, "isoformat"):
            result[k] = v.isoformat()
        elif hasattr(v, "hex") and not isinstance(v, (int, float)):
            result[k] = str(v)
    return result


# ---------------------------------------------------------------------------
# GET /records  (and GET /signals as alias)
# ---------------------------------------------------------------------------

@router.get("/records")
@router.get("/signals")
def list_records(
    signal_type: str | None = Query(default=None),
    domain: str | None = Query(default=None),
    status: str = Query(default="active"),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    learner_id = _learner_id()

    conditions = ["learner_id = %s", "status = %s"]
    params: list[Any] = [learner_id, status]

    if signal_type:
        conditions.append("signal_type = %s")
        params.append(signal_type)

    if domain:
        conditions.append("subject->>'domain' = %s")
        params.append(domain)

    where = " AND ".join(conditions)

    count_row = db.query_one(
        f"SELECT COUNT(*) AS total FROM memory_records WHERE {where}",
        tuple(params),
    )
    total = int(count_row["total"]) if count_row else 0

    rows = db.query(
        f"""
        SELECT {_MEMORY_COLS} FROM memory_records
        WHERE {where}
        ORDER BY updated_at DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params) + (limit, offset),
    )
    return {"records": [_row_to_dict(r) for r in rows], "total": total}


# ---------------------------------------------------------------------------
# POST /records
# ---------------------------------------------------------------------------

@router.post("/records", status_code=201)
def create_record(body: CreateMemoryRecord) -> dict[str, Any]:
    learner_id = _learner_id()

    subject_json = json.dumps(body.subject.model_dump())
    tags = list(body.tags)

    # Generate embedding from content (stored as vector, skip if unavailable)
    embedding: list[float] = []
    try:
        embedding = get_embedding(body.content)
    except Exception as exc:
        logger.warning("Embedding generation failed: %s", exc)

    if embedding:
        emb_sql = "%s::vector"
        emb_val: Any = str(embedding)
    else:
        emb_sql = "NULL"
        emb_val = None

    row = db.query_one(
        f"""
        INSERT INTO memory_records
            (learner_id, signal_type, subject, content, evidence,
             confidence, durability, source, status, tags, embedding)
        VALUES
            (%s, %s, %s::jsonb, %s, %s,
             %s, %s, %s, 'active', %s, {emb_sql})
        RETURNING id, learner_id, signal_type, subject, content, evidence,
                  confidence, durability, source, status, tags,
                  created_at, updated_at, decayed_at, last_reviewed_at
        """,
        (
            learner_id,
            body.signal_type,
            subject_json,
            body.content,
            body.evidence,
            body.confidence,
            body.durability,
            body.source,
            tags,
            *([emb_val] if embedding else []),
        ),
    )
    if row is None:
        raise HTTPException(status_code=500, detail="Insert failed")
    return {"record": _row_to_dict(row)}


# ---------------------------------------------------------------------------
# GET /records/{id}
# ---------------------------------------------------------------------------

@router.get("/records/{record_id}")
def get_record(record_id: str) -> dict[str, Any]:
    learner_id = _learner_id()
    row = db.query_one(
        f"SELECT {_MEMORY_COLS} FROM memory_records WHERE id = %s AND learner_id = %s",
        (record_id, learner_id),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Record not found")
    return {"record": _row_to_dict(row)}


# ---------------------------------------------------------------------------
# PUT /records/{id}
# ---------------------------------------------------------------------------

@router.put("/records/{record_id}")
def update_record(record_id: str, body: UpdateMemoryRecord) -> dict[str, Any]:
    learner_id = _learner_id()

    # Check existence
    existing = db.query_one(
        "SELECT id FROM memory_records WHERE id = %s AND learner_id = %s",
        (record_id, learner_id),
    )
    if existing is None:
        raise HTTPException(status_code=404, detail="Record not found")

    set_clauses: list[str] = []
    params: list[Any] = []

    update_data = body.model_dump(exclude_none=True)
    for field, value in update_data.items():
        if field == "subject":
            set_clauses.append("subject = %s::jsonb")
            params.append(json.dumps(value if isinstance(value, dict) else value.model_dump()))
        elif field == "tags":
            set_clauses.append("tags = %s")
            params.append(list(value))
        else:
            set_clauses.append(f"{field} = %s")
            params.append(value)

    if not set_clauses:
        raise HTTPException(status_code=400, detail="No fields to update")

    set_clauses.append("updated_at = now()")
    params.extend([record_id, learner_id])

    row = db.query_one(
        f"""
        UPDATE memory_records
        SET {', '.join(set_clauses)}
        WHERE id = %s AND learner_id = %s
        RETURNING id, learner_id, signal_type, subject, content, evidence,
                  confidence, durability, source, status, tags,
                  created_at, updated_at, decayed_at, last_reviewed_at
        """,
        tuple(params),
    )
    if row is None:
        raise HTTPException(status_code=500, detail="Update failed")
    return {"record": _row_to_dict(row)}


# ---------------------------------------------------------------------------
# DELETE /records  — permanently delete ALL records for this learner
# ---------------------------------------------------------------------------

@router.delete("/records")
def clear_all_records() -> dict[str, Any]:
    learner_id = _learner_id()
    db.execute(
        "DELETE FROM memory_records WHERE learner_id = %s",
        (learner_id,),
    )
    return {"ok": True, "message": "All memory records permanently deleted"}


# ---------------------------------------------------------------------------
# DELETE /records/{id}  — permanent hard delete
# ---------------------------------------------------------------------------

@router.delete("/records/{record_id}")
def delete_record(record_id: str) -> dict[str, Any]:
    learner_id = _learner_id()
    existing = db.query_one(
        "SELECT id FROM memory_records WHERE id = %s AND learner_id = %s",
        (record_id, learner_id),
    )
    if existing is None:
        raise HTTPException(status_code=404, detail="Record not found")

    db.execute(
        "DELETE FROM memory_records WHERE id = %s AND learner_id = %s",
        (record_id, learner_id),
    )
    return {"ok": True}


# ---------------------------------------------------------------------------
# GET /search?q=...
# ---------------------------------------------------------------------------

@router.get("/search")
def search_records(
    q: str = Query(..., description="Search query"),
    limit: int = Query(default=10, ge=1, le=100),
) -> dict[str, Any]:
    from backend.services.search import hybrid_search

    learner_id = _learner_id()
    try:
        results = hybrid_search(learner_id=learner_id, query=q, limit=limit)
    except Exception as exc:
        logger.error("hybrid_search failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Search failed: {exc}")
    return {"results": results, "total": len(results)}
