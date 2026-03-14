from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any

from backend.memory_engine import (
    compute_salience,
    consolidation_state,
    decay_rate_for_bucket,
    effective_strength,
    memory_nature_for_bucket,
    reinforce,
    strength_label,
    days_until_dormant,
    DORMANT_THRESHOLD,
    AT_RISK_THRESHOLD,
    _parse_dt,
)


NON_ALNUM = re.compile(r"[^a-z0-9]+", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class BucketSeed:
    slug: str
    name: str
    description: str


DEFAULT_BUCKET_SEEDS: tuple[BucketSeed, ...] = (
    BucketSeed(
        slug="profile",
        name="Learner Profile",
        description="Learner identity: program, institution, year, major, and background summary sourced from the LMS.",
    ),
    BucketSeed(
        slug="goals",
        name="Learning Goals",
        description="Short and long-term learning objectives, target skills, and career goals tied to coursework.",
    ),
    BucketSeed(
        slug="progress",
        name="Learning Progress",
        description="Course and module completion status, what is currently in-flight, and last active activity from the LMS.",
    ),
    BucketSeed(
        slug="performance",
        name="Performance History",
        description="Grades, quiz scores, assignment outcomes, and score trends sourced from LMS gradebook and assessments.",
    ),
    BucketSeed(
        slug="knowledge_gaps",
        name="Knowledge Gaps",
        description="Topics and concepts the learner consistently struggles with, misconceptions, and areas needing reinforcement.",
    ),
    BucketSeed(
        slug="mastery",
        name="Mastery",
        description="Confirmed understood concepts, completed knowledge domains, and skills the learner has demonstrated proficiency in.",
    ),
    BucketSeed(
        slug="preferences",
        name="Learning Preferences",
        description="Preferred explanation style, format (video, text, examples), depth, pacing, and language preferences.",
    ),
    BucketSeed(
        slug="schedule",
        name="Schedule & Deadlines",
        description="Upcoming deadlines, exam dates, available study time, and course calendar events from the LMS.",
    ),
)


class PMWPostgresError(RuntimeError):
    """Raised for PostgreSQL-backed PMW storage errors."""


class PMWPostgresStore:
    def __init__(self, dsn: str, psql_bin: str | None = None) -> None:
        self.dsn = dsn.strip()
        self.psql_bin = psql_bin or shutil.which("psql") or "psql"
        if not self.dsn:
            raise PMWPostgresError("PMW PostgreSQL DSN is required.")

    def ensure_schema(self) -> None:
        schema_sql = """
        CREATE TABLE IF NOT EXISTS pmw_buckets (
            id BIGSERIAL PRIMARY KEY,
            learner_id TEXT NOT NULL,
            bucket_slug TEXT NOT NULL,
            display_name TEXT NOT NULL,
            description TEXT NOT NULL,
            description_embedding DOUBLE PRECISION[] NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (learner_id, bucket_slug)
        );

        CREATE TABLE IF NOT EXISTS pmw_memories (
            id BIGSERIAL PRIMARY KEY,
            learner_id TEXT NOT NULL,
            bucket_slug TEXT NOT NULL,
            memory_key TEXT NOT NULL,
            title TEXT NOT NULL,
            content_text TEXT NOT NULL,
            tags TEXT[] NOT NULL DEFAULT '{}'::text[],
            attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
            content_embedding DOUBLE PRECISION[] NOT NULL,
            embedding_model TEXT NOT NULL DEFAULT 'pmw-hash-v2',
            source TEXT NOT NULL DEFAULT 'manual',
            summary TEXT NOT NULL DEFAULT '',
            word_count INTEGER NOT NULL DEFAULT 0,
            char_count INTEGER NOT NULL DEFAULT 0,
            -- Human memory model fields
            base_strength DOUBLE PRECISION NOT NULL DEFAULT 1.0,
            decay_rate DOUBLE PRECISION NOT NULL DEFAULT 0.1,
            salience DOUBLE PRECISION NOT NULL DEFAULT 0.5,
            last_recalled_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            recall_count INTEGER NOT NULL DEFAULT 0,
            memory_nature TEXT NOT NULL DEFAULT 'semantic',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (learner_id, bucket_slug, memory_key),
            CONSTRAINT fk_bucket
                FOREIGN KEY (learner_id, bucket_slug)
                REFERENCES pmw_buckets (learner_id, bucket_slug)
                ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_pmw_buckets_learner ON pmw_buckets (learner_id);
        CREATE INDEX IF NOT EXISTS idx_pmw_memories_lookup ON pmw_memories (learner_id, bucket_slug, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_pmw_memories_strength ON pmw_memories (learner_id, base_strength, last_recalled_at);

        CREATE TABLE IF NOT EXISTS pmw_access_log (
            id BIGSERIAL PRIMARY KEY,
            logged_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            learner_id TEXT NOT NULL,
            app_id TEXT NOT NULL,
            action TEXT NOT NULL,
            bucket_slug TEXT NOT NULL DEFAULT '',
            memory_key TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_pmw_access_log_lookup
            ON pmw_access_log (learner_id, app_id, logged_at DESC);
        """
        self._execute(schema_sql)

        # Migrate existing tables to add human memory columns (idempotent)
        migration_sql = """
        ALTER TABLE pmw_memories ADD COLUMN IF NOT EXISTS base_strength DOUBLE PRECISION NOT NULL DEFAULT 1.0;
        ALTER TABLE pmw_memories ADD COLUMN IF NOT EXISTS decay_rate DOUBLE PRECISION NOT NULL DEFAULT 0.1;
        ALTER TABLE pmw_memories ADD COLUMN IF NOT EXISTS salience DOUBLE PRECISION NOT NULL DEFAULT 0.5;
        ALTER TABLE pmw_memories ADD COLUMN IF NOT EXISTS last_recalled_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
        ALTER TABLE pmw_memories ADD COLUMN IF NOT EXISTS recall_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE pmw_memories ADD COLUMN IF NOT EXISTS memory_nature TEXT NOT NULL DEFAULT 'semantic';
        CREATE INDEX IF NOT EXISTS idx_pmw_memories_strength ON pmw_memories (learner_id, base_strength, last_recalled_at);
        """
        self._execute(migration_sql)

    def seed_default_buckets(self, *, learner_id: str) -> None:
        for seed in DEFAULT_BUCKET_SEEDS:
            self._upsert_bucket(
                learner_id=learner_id,
                bucket_slug=seed.slug,
                display_name=seed.name,
                description=seed.description,
                preserve_existing_name=True,
            )

    def list_buckets(self, *, learner_id: str) -> list[dict[str, Any]]:
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.name), '[]'::json)::text
        FROM (
            SELECT
                b.bucket_slug AS memory_type,
                b.display_name AS name,
                b.description AS description,
                b.created_at::text AS created_at,
                b.updated_at::text AS updated_at,
                COALESCE(COUNT(m.id), 0)::int AS item_count
            FROM pmw_buckets b
            LEFT JOIN pmw_memories m
                ON m.learner_id = b.learner_id
               AND m.bucket_slug = b.bucket_slug
            WHERE b.learner_id = {self._q(learner_id)}
            GROUP BY b.bucket_slug, b.display_name, b.description, b.created_at, b.updated_at
        ) t;
        """
        return self._query_json_array(sql)

    def create_bucket(
        self,
        *,
        learner_id: str,
        name: str,
        description: str,
        bucket_slug: str | None = None,
    ) -> dict[str, Any]:
        display_name = name.strip()
        if not display_name:
            raise PMWPostgresError("Bucket name is required.")
        desc = description.strip()
        if not desc:
            raise PMWPostgresError("Bucket description is required.")
        slug = self.slugify(bucket_slug or display_name)
        self._upsert_bucket(
            learner_id=learner_id,
            bucket_slug=slug,
            display_name=display_name,
            description=desc,
            preserve_existing_name=False,
        )
        bucket = self.get_bucket(learner_id=learner_id, bucket_slug=slug)
        if bucket is None:
            raise PMWPostgresError("Bucket create failed.")
        return bucket

    def delete_bucket(self, *, learner_id: str, bucket_slug: str) -> bool:
        slug = self.slugify(bucket_slug)
        sql = f"""
        DELETE FROM pmw_buckets
         WHERE learner_id = {self._q(learner_id)}
           AND bucket_slug = {self._q(slug)};
        """
        deleted = self._query_scalar_int(f"WITH d AS ({sql.strip().rstrip(';')} RETURNING 1) SELECT COUNT(*) FROM d;")
        return deleted > 0

    def get_bucket(self, *, learner_id: str, bucket_slug: str) -> dict[str, Any] | None:
        slug = self.slugify(bucket_slug)
        sql = f"""
        SELECT COALESCE(row_to_json(t)::text, '')
        FROM (
            SELECT
                b.bucket_slug AS memory_type,
                b.display_name AS name,
                b.description AS description,
                b.created_at::text AS created_at,
                b.updated_at::text AS updated_at,
                COALESCE(COUNT(m.id), 0)::int AS item_count
            FROM pmw_buckets b
            LEFT JOIN pmw_memories m
                ON m.learner_id = b.learner_id
               AND m.bucket_slug = b.bucket_slug
            WHERE b.learner_id = {self._q(learner_id)}
              AND b.bucket_slug = {self._q(slug)}
            GROUP BY b.bucket_slug, b.display_name, b.description, b.created_at, b.updated_at
        ) t;
        """
        result = self._query_json_object(sql)
        return result

    def list_memories(
        self,
        *,
        learner_id: str,
        bucket_slug: str,
        prefix: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        slug = self.slugify(bucket_slug)
        pref_sql = ""
        if prefix and prefix.strip():
            pref_sql = f"AND memory_key LIKE {self._q(prefix.strip().lstrip('/'))} || '%'"
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.updated_at DESC), '[]'::json)::text
        FROM (
            SELECT
                memory_key AS entry_id,
                memory_key AS key,
                bucket_slug AS memory_type,
                title,
                content_text AS plain_text,
                tags,
                attributes,
                source,
                embedding_model,
                COALESCE(array_length(content_embedding, 1), 0)::int AS vector_dims,
                base_strength,
                decay_rate,
                salience,
                last_recalled_at::text AS last_recalled_at,
                recall_count,
                memory_nature,
                created_at::text AS created_at,
                updated_at::text AS updated_at
            FROM pmw_memories
            WHERE learner_id = {self._q(learner_id)}
              AND bucket_slug = {self._q(slug)}
              {pref_sql}
            ORDER BY updated_at DESC
            LIMIT {max(1, min(limit, 1000))}
        ) t;
        """
        return self._query_json_array(sql)

    def list_latest_memories(
        self,
        *,
        learner_id: str,
        bucket_slug: str | None = None,
        source_prefix: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        where_bucket = ""
        if bucket_slug and bucket_slug.strip():
            where_bucket = f"AND m.bucket_slug = {self._q(self.slugify(bucket_slug))}"
        where_source = ""
        if source_prefix and source_prefix.strip():
            where_source = f"AND m.source LIKE {self._q(source_prefix.strip())} || '%'"
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.updated_at DESC), '[]'::json)::text
        FROM (
            SELECT
                m.memory_key AS entry_id,
                m.memory_key AS key,
                m.bucket_slug AS memory_type,
                b.display_name AS memory_type_name,
                m.title AS title,
                m.content_text AS plain_text,
                m.tags,
                m.attributes,
                m.source,
                m.embedding_model,
                COALESCE(array_length(m.content_embedding, 1), 0)::int AS vector_dims,
                m.base_strength,
                m.decay_rate,
                m.salience,
                m.last_recalled_at::text AS last_recalled_at,
                m.recall_count,
                m.memory_nature,
                m.created_at::text AS created_at,
                m.updated_at::text AS updated_at
            FROM pmw_memories m
            JOIN pmw_buckets b
              ON b.learner_id = m.learner_id
             AND b.bucket_slug = m.bucket_slug
            WHERE m.learner_id = {self._q(learner_id)}
              {where_bucket}
              {where_source}
            ORDER BY m.updated_at DESC
            LIMIT {max(1, min(limit, 200))}
        ) t;
        """
        return self._query_json_array(sql)

    def get_memory(self, *, learner_id: str, bucket_slug: str, memory_key: str) -> dict[str, Any] | None:
        slug = self.slugify(bucket_slug)
        key = self._normalize_key(memory_key)
        sql = f"""
        SELECT COALESCE(row_to_json(t)::text, '')
        FROM (
            SELECT
                m.memory_key AS entry_id,
                m.memory_key AS key,
                m.bucket_slug AS memory_type,
                b.display_name AS memory_type_name,
                m.title AS title,
                m.content_text AS plain_text,
                m.tags,
                m.attributes,
                m.source,
                m.embedding_model,
                COALESCE(array_length(m.content_embedding, 1), 0)::int AS vector_dims,
                m.base_strength,
                m.decay_rate,
                m.salience,
                m.last_recalled_at::text AS last_recalled_at,
                m.recall_count,
                m.memory_nature,
                m.created_at::text AS created_at,
                m.updated_at::text AS updated_at
            FROM pmw_memories m
            JOIN pmw_buckets b
              ON b.learner_id = m.learner_id
             AND b.bucket_slug = m.bucket_slug
            WHERE m.learner_id = {self._q(learner_id)}
              AND m.bucket_slug = {self._q(slug)}
              AND m.memory_key = {self._q(key)}
            LIMIT 1
        ) t;
        """
        return self._query_json_object(sql)

    def recall_memory(self, *, learner_id: str, bucket_slug: str, memory_key: str) -> dict[str, Any] | None:
        """
        Record a retrieval event for a memory, applying spaced repetition strengthening.
        Returns the updated memory record.
        """
        slug = self.slugify(bucket_slug)
        key = self._normalize_key(memory_key)
        record = self.get_memory(learner_id=learner_id, bucket_slug=slug, memory_key=key)
        if record is None:
            return None

        now = datetime.now(timezone.utc)
        base_strength = float(record.get("base_strength") or 1.0)
        decay_rate    = float(record.get("decay_rate") or 0.1)
        salience      = float(record.get("salience") or 0.5)
        last_recalled = _parse_dt(record.get("last_recalled_at")) or now

        new_strength, new_decay = reinforce(base_strength, decay_rate, salience, last_recalled, now)

        sql = f"""
        UPDATE pmw_memories
           SET base_strength    = {new_strength},
               decay_rate       = {new_decay},
               last_recalled_at = NOW(),
               recall_count     = recall_count + 1,
               updated_at       = NOW()
         WHERE learner_id  = {self._q(learner_id)}
           AND bucket_slug  = {self._q(slug)}
           AND memory_key   = {self._q(key)};
        """
        self._execute(sql)
        return self.get_memory(learner_id=learner_id, bucket_slug=slug, memory_key=key)

    def list_all_memories_for_health(self, *, learner_id: str) -> list[dict[str, Any]]:
        """Fetch lightweight records (strength fields only) for health computation."""
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json)::text
        FROM (
            SELECT
                bucket_slug AS memory_type,
                base_strength,
                decay_rate,
                salience,
                last_recalled_at::text AS last_recalled_at,
                recall_count,
                memory_nature,
                created_at::text AS created_at
            FROM pmw_memories
            WHERE learner_id = {self._q(learner_id)}
        ) t;
        """
        return self._query_json_array(sql)

    def list_at_risk_memories(self, *, learner_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """
        Return memories that are fading (strength in dormant–at_risk range).
        Fetches candidates and filters by computed effective strength in Python.
        """
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.last_recalled_at ASC), '[]'::json)::text
        FROM (
            SELECT
                m.memory_key AS entry_id,
                m.memory_key AS key,
                m.bucket_slug AS memory_type,
                b.display_name AS memory_type_name,
                m.title,
                m.content_text AS plain_text,
                m.source,
                m.base_strength,
                m.decay_rate,
                m.salience,
                m.last_recalled_at::text AS last_recalled_at,
                m.recall_count,
                m.memory_nature,
                m.created_at::text AS created_at,
                m.updated_at::text AS updated_at
            FROM pmw_memories m
            JOIN pmw_buckets b
              ON b.learner_id = m.learner_id
             AND b.bucket_slug = m.bucket_slug
            WHERE m.learner_id = {self._q(learner_id)}
        ) t
        LIMIT 500;
        """
        all_rows = self._query_json_array(sql)
        now = datetime.now(timezone.utc)
        at_risk = []
        for row in all_rows:
            s = effective_strength(
                float(row.get("base_strength") or 1.0),
                float(row.get("decay_rate") or 0.1),
                float(row.get("salience") or 0.5),
                _parse_dt(row.get("last_recalled_at")) or now,
                now,
            )
            if DORMANT_THRESHOLD <= s < AT_RISK_THRESHOLD:
                row["effective_strength"] = s
                at_risk.append(row)
        at_risk.sort(key=lambda r: r.get("effective_strength") or 0.0)
        return at_risk[:limit]

    def list_dormant_memories(self, *, learner_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Return memories that have decayed below the dormant threshold."""
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.last_recalled_at ASC), '[]'::json)::text
        FROM (
            SELECT
                m.memory_key AS entry_id,
                m.memory_key AS key,
                m.bucket_slug AS memory_type,
                b.display_name AS memory_type_name,
                m.title,
                m.content_text AS plain_text,
                m.source,
                m.base_strength,
                m.decay_rate,
                m.salience,
                m.last_recalled_at::text AS last_recalled_at,
                m.recall_count,
                m.memory_nature,
                m.created_at::text AS created_at,
                m.updated_at::text AS updated_at
            FROM pmw_memories m
            JOIN pmw_buckets b
              ON b.learner_id = m.learner_id
             AND b.bucket_slug = m.bucket_slug
            WHERE m.learner_id = {self._q(learner_id)}
        ) t
        LIMIT 500;
        """
        all_rows = self._query_json_array(sql)
        now = datetime.now(timezone.utc)
        dormant = []
        for row in all_rows:
            s = effective_strength(
                float(row.get("base_strength") or 1.0),
                float(row.get("decay_rate") or 0.1),
                float(row.get("salience") or 0.5),
                _parse_dt(row.get("last_recalled_at")) or now,
                now,
            )
            if s < DORMANT_THRESHOLD:
                row["effective_strength"] = s
                dormant.append(row)
        dormant.sort(key=lambda r: r.get("effective_strength") or 0.0)
        return dormant[:limit]

    def list_memories_by_consolidation_state(
        self,
        *,
        learner_id: str,
        consolidation_state_filter: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return memories in a given consolidation state, computed in Python."""
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json)::text
        FROM (
            SELECT
                m.memory_key AS entry_id,
                m.memory_key AS key,
                m.bucket_slug AS memory_type,
                b.display_name AS memory_type_name,
                m.title,
                m.content_text AS plain_text,
                m.tags,
                m.attributes,
                m.source,
                m.base_strength,
                m.decay_rate,
                m.salience,
                m.last_recalled_at::text AS last_recalled_at,
                m.recall_count,
                m.memory_nature,
                m.created_at::text AS created_at,
                m.updated_at::text AS updated_at
            FROM pmw_memories m
            JOIN pmw_buckets b ON b.learner_id = m.learner_id AND b.bucket_slug = m.bucket_slug
            WHERE m.learner_id = {self._q(learner_id)}
            LIMIT 2000
        ) t;
        """
        all_rows = self._query_json_array(sql)
        now = datetime.now(timezone.utc)
        matched = []
        for row in all_rows:
            s = effective_strength(
                float(row.get("base_strength") or 1.0),
                float(row.get("decay_rate") or 0.1),
                float(row.get("salience") or 0.5),
                _parse_dt(row.get("last_recalled_at")) or now,
                now,
            )
            rc = int(row.get("recall_count") or 0)
            created = _parse_dt(row.get("created_at")) or now
            cs = consolidation_state(rc, s, created, now)
            if cs == consolidation_state_filter:
                row["effective_strength"] = s
                matched.append(row)
        matched.sort(key=lambda r: r.get("effective_strength") or 0.0)
        return matched[:limit]

    def upsert_memory(
        self,
        *,
        learner_id: str,
        bucket_slug: str,
        memory_key: str | None,
        title: str,
        content_text: str,
        tags: list[str],
        attributes: dict[str, Any],
        source: str,
    ) -> dict[str, Any]:
        slug = self.slugify(bucket_slug)
        bucket = self.get_bucket(learner_id=learner_id, bucket_slug=slug)
        if bucket is None:
            raise PMWPostgresError(f"Unknown bucket: {bucket_slug!r}")

        normalized_text = content_text.strip()
        if not normalized_text:
            raise PMWPostgresError("Memory text is required.")
        normalized_title = title.strip() or self.default_title(normalized_text)
        key = self._normalize_key(memory_key) if memory_key else self.build_auto_key(normalized_title)
        normalized_tags = [item.strip() for item in tags if item and item.strip()]
        normalized_source = source.strip() or "manual"

        embedding = self.text_embedding(f"{normalized_title}\n{normalized_text}")
        summary = self._summary(normalized_text)
        word_count = len([item for item in normalized_text.split() if item])
        char_count = len(normalized_text)

        # Human memory fields
        init_decay = decay_rate_for_bucket(slug)
        init_salience = compute_salience(normalized_text, slug, normalized_source)
        init_nature = memory_nature_for_bucket(slug)

        sql = f"""
        INSERT INTO pmw_memories (
            learner_id,
            bucket_slug,
            memory_key,
            title,
            content_text,
            tags,
            attributes,
            content_embedding,
            embedding_model,
            source,
            summary,
            word_count,
            char_count,
            base_strength,
            decay_rate,
            salience,
            last_recalled_at,
            recall_count,
            memory_nature,
            created_at,
            updated_at
        ) VALUES (
            {self._q(learner_id)},
            {self._q(slug)},
            {self._q(key)},
            {self._q(normalized_title)},
            {self._q(normalized_text)},
            {self._text_array(normalized_tags)},
            {self._jsonb(attributes)},
            {self._float_array(embedding)},
            'pmw-hash-v2',
            {self._q(normalized_source)},
            {self._q(summary)},
            {word_count},
            {char_count},
            1.0,
            {init_decay},
            {init_salience},
            NOW(),
            0,
            {self._q(init_nature)},
            NOW(),
            NOW()
        )
        ON CONFLICT (learner_id, bucket_slug, memory_key)
        DO UPDATE SET
            title = EXCLUDED.title,
            content_text = EXCLUDED.content_text,
            tags = EXCLUDED.tags,
            attributes = EXCLUDED.attributes,
            content_embedding = EXCLUDED.content_embedding,
            embedding_model = EXCLUDED.embedding_model,
            source = EXCLUDED.source,
            summary = EXCLUDED.summary,
            word_count = EXCLUDED.word_count,
            char_count = EXCLUDED.char_count,
            salience = EXCLUDED.salience,
            memory_nature = EXCLUDED.memory_nature,
            base_strength = 1.0,
            last_recalled_at = NOW(),
            updated_at = NOW();
        """
        self._execute(sql)

        record = self.get_memory(learner_id=learner_id, bucket_slug=slug, memory_key=key)
        if record is None:
            raise PMWPostgresError("Memory save failed.")
        return record

    def bulk_upsert_memories(
        self,
        *,
        learner_id: str,
        entries: list[dict[str, Any]],
        batch_size: int = 200,
    ) -> int:
        """
        Bulk-upsert memory entries in batches of `batch_size` rows per SQL statement.
        Each entry must have: bucket_slug, memory_key, title, content_text,
        tags (list[str]), attributes (dict), source (str).
        Returns total number of rows processed.
        """
        if not entries:
            return 0

        # Pre-compute all derived fields in Python (no DB round-trip per row)
        rows: list[tuple] = []
        for e in entries:
            slug  = self.slugify(e["bucket_slug"])
            key   = self._normalize_key(e["memory_key"])
            text  = (e.get("content_text") or "").strip()
            if not text:
                continue
            title = (e.get("title") or "").strip() or self.default_title(text)
            tags  = [t.strip() for t in (e.get("tags") or []) if t and t.strip()]
            attrs = e.get("attributes") or {}
            src   = (e.get("source") or "manual").strip()

            embedding  = self.text_embedding(f"{title}\n{text}")
            summary    = self._summary(text)
            word_count = len([w for w in text.split() if w])
            char_count = len(text)

            # Human memory fields
            init_decay    = decay_rate_for_bucket(slug)
            init_salience = compute_salience(text, slug, src)
            init_nature   = memory_nature_for_bucket(slug)

            rows.append((learner_id, slug, key, title, text,
                         tags, attrs, embedding, src,
                         summary, word_count, char_count,
                         init_decay, init_salience, init_nature))

        total = 0
        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            values_parts = []
            for r in batch:
                (lid, slug, key, title, text, tags, attrs, emb, src,
                 summary, wc, cc, idecay, isal, inature) = r
                values_parts.append(
                    f"  ({self._q(lid)}, {self._q(slug)}, {self._q(key)}, "
                    f"{self._q(title)}, {self._q(text)}, "
                    f"{self._text_array(tags)}, {self._jsonb(attrs)}, "
                    f"{self._float_array(emb)}, 'pmw-hash-v2', "
                    f"{self._q(src)}, {self._q(summary)}, "
                    f"{wc}, {cc}, "
                    f"1.0, {idecay}, {isal}, NOW(), 0, {self._q(inature)}, "
                    f"NOW(), NOW())"
                )
            sql = f"""
INSERT INTO pmw_memories (
    learner_id, bucket_slug, memory_key,
    title, content_text,
    tags, attributes,
    content_embedding, embedding_model,
    source, summary, word_count, char_count,
    base_strength, decay_rate, salience, last_recalled_at, recall_count, memory_nature,
    created_at, updated_at
) VALUES
{',\n'.join(values_parts)}
ON CONFLICT (learner_id, bucket_slug, memory_key)
DO UPDATE SET
    title             = EXCLUDED.title,
    content_text      = EXCLUDED.content_text,
    tags              = EXCLUDED.tags,
    attributes        = EXCLUDED.attributes,
    content_embedding = EXCLUDED.content_embedding,
    embedding_model   = EXCLUDED.embedding_model,
    source            = EXCLUDED.source,
    summary           = EXCLUDED.summary,
    word_count        = EXCLUDED.word_count,
    char_count        = EXCLUDED.char_count,
    salience          = EXCLUDED.salience,
    memory_nature     = EXCLUDED.memory_nature,
    base_strength     = 1.0,
    last_recalled_at  = NOW(),
    updated_at        = NOW();
"""
            self._execute(sql)
            total += len(batch)

        return total

    def delete_memory(self, *, learner_id: str, bucket_slug: str, memory_key: str) -> bool:
        slug = self.slugify(bucket_slug)
        key = self._normalize_key(memory_key)
        sql = f"""
        WITH d AS (
            DELETE FROM pmw_memories
             WHERE learner_id = {self._q(learner_id)}
               AND bucket_slug = {self._q(slug)}
               AND memory_key = {self._q(key)}
            RETURNING 1
        )
        SELECT COUNT(*)::int FROM d;
        """
        return self._query_scalar_int(sql) > 0

    def semantic_search(
        self,
        *,
        learner_id: str,
        query: str,
        bucket_slugs: list[str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        text = query.strip()
        if not text:
            return []

        bucket_filter = ""
        if bucket_slugs:
            normalized = [self.slugify(item) for item in bucket_slugs if item and item.strip()]
            if normalized:
                bucket_filter = f"AND m.bucket_slug = ANY ({self._text_array(normalized)})"

        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json)::text
        FROM (
            SELECT
                m.memory_key AS entry_id,
                m.memory_key AS key,
                m.bucket_slug AS memory_type,
                b.display_name AS memory_type_name,
                m.title AS title,
                m.content_text AS plain_text,
                m.tags,
                m.attributes,
                m.source,
                m.embedding_model,
                to_json(m.content_embedding) AS embedding,
                m.base_strength,
                m.decay_rate,
                m.salience,
                m.last_recalled_at::text AS last_recalled_at,
                m.recall_count,
                m.memory_nature,
                m.created_at::text AS created_at,
                m.updated_at::text AS updated_at
            FROM pmw_memories m
            JOIN pmw_buckets b
              ON b.learner_id = m.learner_id
             AND b.bucket_slug = m.bucket_slug
            WHERE m.learner_id = {self._q(learner_id)}
              {bucket_filter}
            ORDER BY m.updated_at DESC
            LIMIT 500
        ) t;
        """
        rows = self._query_json_array(sql)
        query_embedding = self.text_embedding(text)
        now = datetime.now(timezone.utc)
        ranked: list[dict[str, Any]] = []
        for row in rows:
            embedding = row.get("embedding")
            vector = [float(item) for item in embedding] if isinstance(embedding, list) else self.text_embedding(row.get("plain_text", ""))
            semantic_score = self.cosine_similarity(query_embedding, vector)
            # Weight by effective memory strength: stronger memories surface higher
            mem_strength = effective_strength(
                float(row.get("base_strength") or 1.0),
                float(row.get("decay_rate") or 0.1),
                float(row.get("salience") or 0.5),
                _parse_dt(row.get("last_recalled_at")) or now,
                now,
            )
            row.pop("embedding", None)
            row["score"] = round(semantic_score * (0.7 + 0.3 * mem_strength), 4)
            row["semantic_score"] = round(semantic_score, 4)
            ranked.append(row)

        ranked.sort(key=lambda item: item.get("score") or 0.0, reverse=True)
        top_n = max(1, min(limit, 50))
        return ranked[:top_n]

    def log_access(
        self,
        *,
        learner_id: str,
        app_id: str,
        action: str,
        bucket_slug: str = "",
        memory_key: str = "",
        details: str = "",
    ) -> None:
        sql = f"""
        INSERT INTO pmw_access_log (learner_id, app_id, action, bucket_slug, memory_key, details)
        VALUES ({self._q(learner_id)}, {self._q(app_id)}, {self._q(action)},
                {self._q(bucket_slug)}, {self._q(memory_key)}, {self._q(details)});
        """
        try:
            self._execute(sql)
        except Exception:
            pass  # Never let logging break the main operation

    def get_access_log(
        self,
        *,
        learner_id: str,
        app_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        where_app = f"AND app_id = {self._q(app_id)}" if app_id else ""
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.logged_at DESC), '[]'::json)::text
        FROM (
            SELECT
                id,
                logged_at::text AS logged_at,
                app_id,
                action,
                bucket_slug,
                memory_key,
                details
            FROM pmw_access_log
            WHERE learner_id = {self._q(learner_id)}
              {where_app}
            ORDER BY logged_at DESC
            LIMIT {max(1, min(limit, 200))}
        ) t;
        """
        return self._query_json_array(sql)

    def _upsert_bucket(
        self,
        *,
        learner_id: str,
        bucket_slug: str,
        display_name: str,
        description: str,
        preserve_existing_name: bool,
    ) -> None:
        slug = self.slugify(bucket_slug)
        desc = description.strip()
        if not desc:
            raise PMWPostgresError("Bucket description is required.")
        name = display_name.strip() or slug.replace("_", " ").title()
        desc_embedding = self.text_embedding(desc)

        name_sql = "display_name = pmw_buckets.display_name" if preserve_existing_name else "display_name = EXCLUDED.display_name"
        sql = f"""
        INSERT INTO pmw_buckets (
            learner_id,
            bucket_slug,
            display_name,
            description,
            description_embedding,
            created_at,
            updated_at
        ) VALUES (
            {self._q(learner_id)},
            {self._q(slug)},
            {self._q(name)},
            {self._q(desc)},
            {self._float_array(desc_embedding)},
            NOW(),
            NOW()
        )
        ON CONFLICT (learner_id, bucket_slug)
        DO UPDATE SET
            {name_sql},
            description = COALESCE(NULLIF(pmw_buckets.description, ''), EXCLUDED.description),
            description_embedding = CASE
                WHEN COALESCE(NULLIF(pmw_buckets.description, ''), '') = '' THEN EXCLUDED.description_embedding
                ELSE pmw_buckets.description_embedding
            END,
            updated_at = NOW();
        """
        self._execute(sql)

    def _execute(self, sql: str) -> None:
        self._run_psql(sql=sql, parse_json=False)

    def _query_json_array(self, sql: str) -> list[dict[str, Any]]:
        out = self._run_psql(sql=sql, parse_json=True)
        if out is None:
            return []
        if isinstance(out, list):
            return [item for item in out if isinstance(item, dict)]
        return []

    def _query_json_object(self, sql: str) -> dict[str, Any] | None:
        out = self._run_psql(sql=sql, parse_json=True)
        if isinstance(out, dict):
            return out
        return None

    def _query_scalar_int(self, sql: str) -> int:
        out = self._run_psql(sql=sql, parse_json=False)
        value = str(out or "0").strip()
        try:
            return int(value)
        except ValueError:
            return 0

    def _run_psql(self, *, sql: str, parse_json: bool) -> Any:
        cmd = [
            self.psql_bin,
            "--dbname",
            self.dsn,
            "-v",
            "ON_ERROR_STOP=1",
            "-qAt",
            "-c",
            sql,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise PMWPostgresError(proc.stderr.strip() or "psql command failed")

        text = (proc.stdout or "").strip()
        if not parse_json:
            return text
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise PMWPostgresError(f"Invalid JSON returned by psql: {exc}") from exc

    @staticmethod
    def slugify(value: str) -> str:
        candidate = NON_ALNUM.sub("_", value.strip().lower()).strip("_")
        if not candidate:
            raise PMWPostgresError("Bucket name cannot be empty.")
        return candidate[:60]

    @staticmethod
    def build_auto_key(title: str) -> str:
        slug = NON_ALNUM.sub("-", title.lower()).strip("-")[:40] or "note"
        return f"manual/{slug}-{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.json"

    @staticmethod
    def default_title(text: str) -> str:
        first_line = (text.strip().splitlines() or ["Saved note"])[0].strip()
        if not first_line:
            return "Saved note"
        return first_line[:80]

    @staticmethod
    def _summary(text: str) -> str:
        compact = " ".join(text.split())
        return compact[:220]

    @staticmethod
    def _normalize_key(value: str) -> str:
        key = value.strip().lstrip("/")
        if not key:
            raise PMWPostgresError("Memory key is required.")
        if key in {".", ".."} or "/../" in f"/{key}/":
            raise PMWPostgresError("Invalid memory key.")
        if not key.endswith(".json"):
            key = f"{key}.json"
        return key

    @staticmethod
    def text_embedding(text: str, *, dims: int = 48) -> list[float]:
        tokens = [token for token in NON_ALNUM.sub(" ", text.lower()).split() if token]
        vector = [0.0 for _ in range(dims)]
        if not tokens:
            return vector
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = digest[0] % dims
            sign = 1.0 if digest[1] % 2 == 0 else -1.0
            weight = 1.0 + (digest[2] / 255.0)
            vector[idx] += sign * weight
        norm = sum(item * item for item in vector) ** 0.5
        if norm <= 0:
            return vector
        return [item / norm for item in vector]

    @staticmethod
    def cosine_similarity(left: list[float], right: list[float]) -> float:
        if not left or not right:
            return 0.0
        size = min(len(left), len(right))
        dot = sum(left[i] * right[i] for i in range(size))
        left_norm = sum(item * item for item in left[:size]) ** 0.5
        right_norm = sum(item * item for item in right[:size]) ** 0.5
        if left_norm <= 0 or right_norm <= 0:
            return 0.0
        return dot / (left_norm * right_norm)

    @staticmethod
    def _q(value: str) -> str:
        escaped = value.replace("'", "''")
        return f"'{escaped}'"

    def _float_array(self, values: list[float]) -> str:
        items = ",".join(f"{float(item):.10f}" for item in values)
        return f"ARRAY[{items}]::double precision[]"

    def _text_array(self, values: list[str]) -> str:
        if not values:
            return "'{}'::text[]"
        items = ",".join(self._q(item) for item in values)
        return f"ARRAY[{items}]::text[]"

    def _jsonb(self, value: dict[str, Any]) -> str:
        return f"{self._q(json.dumps(value, ensure_ascii=True, sort_keys=True))}::jsonb"
