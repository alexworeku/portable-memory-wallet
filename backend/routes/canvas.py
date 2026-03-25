"""
FastAPI router for Canvas LMS integration.
Prefix: /api
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.canvas_adapter import CanvasAdapter, CanvasError
from backend.runtime import get_runtime

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["canvas"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_adapter() -> CanvasAdapter | None:
    rt = get_runtime()
    if not rt.canvas_base_url or not rt.canvas_token:
        return None
    return CanvasAdapter(rt.canvas_base_url, rt.canvas_token)


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

class SyncRequest(BaseModel):
    course_ids: list[str] | None = None


# ---------------------------------------------------------------------------
# GET /integrations/canvas/courses
# ---------------------------------------------------------------------------

@router.get("/integrations/canvas/courses")
def list_courses() -> dict[str, Any]:
    adapter = _get_adapter()
    if adapter is None:
        return {"courses": []}
    try:
        courses = adapter.get_courses()
        return {
            "courses": [
                {
                    "id": str(c.get("id", "")),
                    "name": c.get("name") or c.get("course_code", ""),
                    "course_code": c.get("course_code", ""),
                    "workflow_state": c.get("workflow_state", ""),
                    "term": (c.get("term") or {}).get("name", ""),
                }
                for c in courses
            ]
        }
    except CanvasError as exc:
        logger.error("Canvas API error listing courses: %s", exc)
        raise HTTPException(status_code=502, detail=f"Canvas API error: {exc}")
    except Exception as exc:
        logger.error("Unexpected error listing courses: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# POST /integrations/canvas/sync
# ---------------------------------------------------------------------------

@router.post("/integrations/canvas/sync")
@router.post("/agents/canvas-sync")
def sync_canvas(body: SyncRequest | None = None) -> dict[str, Any]:
    adapter = _get_adapter()
    if adapter is None:
        raise HTTPException(
            status_code=400,
            detail="CANVAS_BASE_URL and CANVAS_TOKEN must be configured",
        )

    rt = get_runtime()
    course_ids = body.course_ids if body else None

    try:
        from backend.services.canvas_sync import sync_all
        result = sync_all(
            learner_id=rt.learner_id,
            adapter=adapter,
            course_ids=course_ids,
        )
        return result
    except ImportError:
        # Fallback: basic sync via CanvasAdapter
        logger.warning("canvas_sync service not available, falling back to basic sync")
        return _basic_sync(rt.learner_id, adapter, course_ids)
    except CanvasError as exc:
        logger.error("Canvas API error during sync: %s", exc)
        raise HTTPException(status_code=502, detail=f"Canvas API error: {exc}")
    except Exception as exc:
        logger.error("Canvas sync failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc))


def _basic_sync(
    learner_id: str,
    adapter: CanvasAdapter,
    course_ids: list[str] | None,
) -> dict[str, Any]:
    """Minimal fallback sync that just fetches courses and assignments."""
    saved = 0
    skipped = 0
    errors: list[str] = []

    try:
        courses = adapter.get_courses()
    except Exception as exc:
        return {"saved": 0, "skipped": 0, "errors": [f"Failed to fetch courses: {exc}"]}

    for course in courses:
        cid = str(course.get("id", ""))
        if course_ids and cid not in course_ids:
            skipped += 1
            continue
        try:
            from backend import db
            import json as _json
            import hashlib

            course_name = course.get("name", "")
            content = _json.dumps(course, ensure_ascii=False)
            content_hash = hashlib.md5(content.encode()).hexdigest()

            existing = db.query_one(
                """
                SELECT id FROM canvas_documents
                WHERE learner_id = %s AND course_id = %s AND content_type = 'course'
                  AND content_hash = %s
                """,
                (learner_id, cid, content_hash),
            )
            if existing:
                skipped += 1
                continue

            db.execute(
                """
                INSERT INTO canvas_documents
                    (learner_id, course_id, course_name, content_type, title,
                     content_hash, extracted_text, word_count)
                VALUES (%s, %s, %s, 'course', %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (
                    learner_id,
                    cid,
                    course_name,
                    course_name,
                    content_hash,
                    content[:500],
                    len(content.split()),
                ),
            )
            saved += 1
        except Exception as exc:
            errors.append(f"Course {cid}: {exc}")

    return {"saved": saved, "skipped": skipped, "errors": errors}
