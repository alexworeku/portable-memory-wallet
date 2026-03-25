"""
PostgreSQL connection pool with pgvector support.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Generator

import psycopg2
import psycopg2.extras
import psycopg2.pool
from pgvector.psycopg2 import register_vector

_pool: psycopg2.pool.ThreadedConnectionPool | None = None


def init_pool(dsn: str, minconn: int = 2, maxconn: int = 20) -> None:
    global _pool
    _pool = psycopg2.pool.ThreadedConnectionPool(minconn, maxconn, dsn=dsn)


@contextmanager
def get_conn() -> Generator[psycopg2.extensions.connection, None, None]:
    assert _pool is not None, "DB pool not initialized — call init_pool() first"
    conn = _pool.getconn()
    try:
        try:
            register_vector(conn)
        except Exception:
            pass  # vector extension may not exist yet; created by ensure_schema
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _pool.putconn(conn)


def execute(sql: str, params: tuple | dict | None = None) -> None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)


def query(sql: str, params: tuple | dict | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]


def query_one(sql: str, params: tuple | dict | None = None) -> dict[str, Any] | None:
    rows = query(sql, params)
    return rows[0] if rows else None


SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS canvas_documents (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    learner_id  TEXT NOT NULL,
    course_id   TEXT,
    course_name TEXT,
    module_id   TEXT,
    module_name TEXT,
    content_type TEXT NOT NULL,
    file_type   TEXT,
    title       TEXT NOT NULL,
    canvas_url  TEXT,
    content_hash TEXT,
    extracted_text TEXT,
    word_count  INTEGER DEFAULT 0,
    created_at  TIMESTAMPTZ DEFAULT now(),
    updated_at  TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS canvas_chunks (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id  UUID NOT NULL REFERENCES canvas_documents(id) ON DELETE CASCADE,
    learner_id   TEXT NOT NULL,
    course_id    TEXT,
    course_name  TEXT,
    module_name  TEXT,
    content_type TEXT,
    chunk_text   TEXT NOT NULL,
    heading      TEXT,
    chunk_index  INTEGER DEFAULT 0,
    page_number  INTEGER,
    embedding    vector(1536),
    fts_index    TSVECTOR,
    metadata     JSONB DEFAULT '{}',
    created_at   TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS canvas_assessments (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    learner_id       TEXT NOT NULL,
    course_id        TEXT NOT NULL,
    course_name      TEXT,
    assignment_id    TEXT NOT NULL,
    assignment_title TEXT,
    assessment_type  TEXT DEFAULT 'assignment',
    score            FLOAT,
    points_possible  FLOAT,
    percentage       FLOAT,
    letter_grade     TEXT,
    is_late          BOOLEAN DEFAULT FALSE,
    is_missing       BOOLEAN DEFAULT FALSE,
    attempt_number   INTEGER DEFAULT 1,
    rubric_assessment JSONB,
    instructor_feedback TEXT,
    submitted_at     TIMESTAMPTZ,
    graded_at        TIMESTAMPTZ,
    created_at       TIMESTAMPTZ DEFAULT now(),
    UNIQUE (learner_id, course_id, assignment_id)
);

CREATE TABLE IF NOT EXISTS canvas_quiz_questions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    learner_id      TEXT NOT NULL,
    assessment_id   UUID REFERENCES canvas_assessments(id) ON DELETE CASCADE,
    course_id       TEXT NOT NULL,
    quiz_id         TEXT,
    question_id     TEXT,
    question_text   TEXT,
    student_answer  TEXT,
    correct_answer  TEXT,
    is_correct      BOOLEAN,
    points_earned   FLOAT DEFAULT 0,
    points_possible FLOAT DEFAULT 1,
    feedback        TEXT,
    embedding       vector(1536),
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS memory_records (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    learner_id     TEXT NOT NULL,
    signal_type    TEXT NOT NULL,
    subject        JSONB NOT NULL DEFAULT '{}',
    content        TEXT NOT NULL,
    evidence       TEXT,
    confidence     FLOAT DEFAULT 0.5,
    durability     TEXT NOT NULL DEFAULT 'medium',
    source         TEXT NOT NULL DEFAULT 'manual',
    status         TEXT NOT NULL DEFAULT 'active',
    tags           TEXT[] DEFAULT '{}',
    embedding      vector(1536),
    created_at     TIMESTAMPTZ DEFAULT now(),
    updated_at     TIMESTAMPTZ DEFAULT now(),
    decayed_at     TIMESTAMPTZ,
    last_reviewed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS signal_queue (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    learner_id      TEXT NOT NULL,
    source_event    TEXT NOT NULL,
    source_content  TEXT NOT NULL,
    source_metadata JSONB DEFAULT '{}',
    status          TEXT DEFAULT 'pending',
    created_at      TIMESTAMPTZ DEFAULT now(),
    processed_at    TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS integration_grants (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id               TEXT NOT NULL,
    client_id             TEXT NOT NULL UNIQUE,
    app_name              TEXT,
    scopes                TEXT[] DEFAULT '{}',
    app_access_profile    JSONB DEFAULT '{}',
    cedar_permissions     JSONB DEFAULT '{}',
    enabled               BOOLEAN DEFAULT TRUE,
    last_memory_access_at TIMESTAMPTZ,
    access_expires_at     TIMESTAMPTZ,
    created_at            TIMESTAMPTZ DEFAULT now(),
    updated_at            TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS access_log (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    learner_id TEXT NOT NULL,
    client_id  TEXT,
    action     TEXT NOT NULL,
    resource   TEXT,
    details    JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_canvas_docs_learner    ON canvas_documents (learner_id);
CREATE INDEX IF NOT EXISTS idx_canvas_docs_course     ON canvas_documents (course_id);
CREATE INDEX IF NOT EXISTS idx_canvas_chunks_learner  ON canvas_chunks (learner_id);
CREATE INDEX IF NOT EXISTS idx_canvas_chunks_doc      ON canvas_chunks (document_id);
CREATE INDEX IF NOT EXISTS idx_canvas_chunks_fts      ON canvas_chunks USING GIN (fts_index);
CREATE INDEX IF NOT EXISTS idx_canvas_assess_learner  ON canvas_assessments (learner_id, course_id);
CREATE INDEX IF NOT EXISTS idx_canvas_quiz_learner    ON canvas_quiz_questions (learner_id);
CREATE INDEX IF NOT EXISTS idx_memory_records_learner ON memory_records (learner_id, status);
CREATE INDEX IF NOT EXISTS idx_memory_records_signal  ON memory_records (learner_id, signal_type);
CREATE INDEX IF NOT EXISTS idx_signal_queue_status    ON signal_queue (status, created_at);
CREATE INDEX IF NOT EXISTS idx_grants_user            ON integration_grants (user_id);
CREATE INDEX IF NOT EXISTS idx_access_log_learner     ON access_log (learner_id, created_at DESC);
"""


def ensure_schema() -> None:
    execute(SCHEMA_SQL)
    # After creating the extension, register the vector type on all pool connections
    conn = _pool.getconn()
    try:
        register_vector(conn)
        conn.commit()
    except Exception:
        conn.rollback()
    finally:
        _pool.putconn(conn)
