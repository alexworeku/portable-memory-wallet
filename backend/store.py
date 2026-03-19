from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any


class MemoryStoreError(RuntimeError):
    """Raised for MemoryStore storage errors."""


class MemoryStore:
    def __init__(self, dsn: str, psql_bin: str | None = None) -> None:
        self.dsn = dsn.strip()
        self.psql_bin = psql_bin or shutil.which("psql") or "psql"
        if not self.dsn:
            raise MemoryStoreError("PostgreSQL DSN is required.")

    # ------------------------------------------------------------------
    # Schema management
    # ------------------------------------------------------------------

    def ensure_schema(self) -> None:
        schema_sql = """
        CREATE TABLE IF NOT EXISTS si_memory_records (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            learner_id TEXT NOT NULL,
            domain TEXT NOT NULL,
            schema_type TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            source_id TEXT,
            title TEXT NOT NULL DEFAULT '',
            structured JSONB NOT NULL DEFAULT '{}',
            summary TEXT NOT NULL DEFAULT '',
            tags TEXT[] NOT NULL DEFAULT '{}',
            confidence FLOAT NOT NULL DEFAULT 0.8,
            verified_by_student BOOLEAN NOT NULL DEFAULT FALSE,
            valid_until TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_sim_source_dedup
            ON si_memory_records(learner_id, source, source_id)
            WHERE source_id IS NOT NULL;

        CREATE INDEX IF NOT EXISTS idx_sim_learner_domain
            ON si_memory_records(learner_id, domain, updated_at DESC);

        CREATE INDEX IF NOT EXISTS idx_sim_schema_type
            ON si_memory_records(learner_id, schema_type);

        CREATE INDEX IF NOT EXISTS idx_sim_valid_until
            ON si_memory_records(learner_id, valid_until)
            WHERE valid_until IS NOT NULL;
        """
        self._execute(schema_sql)
        self._run_migration()

    def _run_migration(self) -> None:
        """Idempotent migration — add table if it doesn't exist (already handled above)."""
        # Also ensure pmw_access_log exists for log_access compatibility
        migration_sql = """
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
        self._execute(migration_sql)

    # ------------------------------------------------------------------
    # CRUD operations
    # ------------------------------------------------------------------

    def create(
        self,
        *,
        learner_id: str,
        domain: str,
        schema_type: str,
        source: str,
        source_id: str | None,
        title: str,
        structured: dict,
        summary: str,
        tags: list[str],
        confidence: float,
        verified_by_student: bool,
        valid_until: str | None,
    ) -> dict:
        source_id_sql = self._q(source_id) if source_id else "NULL"
        sql = f"""
        WITH ins AS (
            INSERT INTO si_memory_records (
                learner_id, domain, schema_type, source, source_id,
                title, structured, summary, tags,
                confidence, verified_by_student, valid_until,
                created_at, updated_at
            ) VALUES (
                {self._q(learner_id)},
                {self._q(domain)},
                {self._q(schema_type)},
                {self._q(source)},
                {source_id_sql},
                {self._q(title)},
                {self._jsonb(structured)},
                {self._q(summary)},
                {self._text_array(tags)},
                {float(confidence)},
                {'TRUE' if verified_by_student else 'FALSE'},
                {self._ts_or_null(valid_until)},
                NOW(),
                NOW()
            ) RETURNING *
        )
        SELECT row_to_json(ins)::text FROM ins;
        """
        result = self._query_json_object(sql)
        if result is None:
            raise MemoryStoreError("Record create failed.")
        return result

    def get(self, *, learner_id: str, record_id: str) -> dict | None:
        sql = f"""
        SELECT row_to_json(t)::text
        FROM (
            SELECT
                id::text AS id, learner_id, domain, schema_type, source,
                source_id, title, structured, summary, tags,
                confidence, verified_by_student,
                valid_until::text AS valid_until,
                created_at::text AS created_at,
                updated_at::text AS updated_at
            FROM si_memory_records
            WHERE id = {self._q(record_id)}::uuid
              AND learner_id = {self._q(learner_id)}
            LIMIT 1
        ) t;
        """
        return self._query_json_object(sql)

    def update(self, *, learner_id: str, record_id: str, **fields) -> dict | None:
        if not fields:
            return self.get(learner_id=learner_id, record_id=record_id)
        set_parts = []
        for key, value in fields.items():
            if key == "structured":
                set_parts.append(f"structured = {self._jsonb(value)}")
            elif key == "tags":
                set_parts.append(f"tags = {self._text_array(value)}")
            elif key == "confidence":
                set_parts.append(f"confidence = {float(value)}")
            elif key == "verified_by_student":
                set_parts.append(f"verified_by_student = {'TRUE' if value else 'FALSE'}")
            elif key == "valid_until":
                set_parts.append(f"valid_until = {self._ts_or_null(value)}")
            elif key in ("domain", "schema_type", "source", "source_id", "title", "summary"):
                set_parts.append(f"{key} = {self._q(str(value)) if value is not None else 'NULL'}")
        set_parts.append("updated_at = NOW()")
        set_clause = ", ".join(set_parts)
        sql = f"""
        WITH upd AS (
            UPDATE si_memory_records
               SET {set_clause}
             WHERE id = {self._q(record_id)}::uuid
               AND learner_id = {self._q(learner_id)}
            RETURNING *
        )
        SELECT row_to_json(upd)::text FROM upd;
        """
        return self._query_json_object(sql)

    def delete(self, *, learner_id: str, record_id: str) -> bool:
        sql = f"""
        WITH d AS (
            DELETE FROM si_memory_records
             WHERE id = {self._q(record_id)}::uuid
               AND learner_id = {self._q(learner_id)}
            RETURNING 1
        )
        SELECT COUNT(*)::int FROM d;
        """
        return self._query_scalar_int(sql) > 0

    def verify(self, *, learner_id: str, record_id: str) -> dict | None:
        sql = f"""
        WITH upd AS (
            UPDATE si_memory_records
               SET verified_by_student = TRUE,
                   updated_at = NOW()
             WHERE id = {self._q(record_id)}::uuid
               AND learner_id = {self._q(learner_id)}
            RETURNING *
        )
        SELECT row_to_json(upd)::text FROM upd;
        """
        return self._query_json_object(sql)

    # ------------------------------------------------------------------
    # List / search
    # ------------------------------------------------------------------

    def list_records(
        self,
        *,
        learner_id: str,
        domain: str | None = None,
        schema_type: str | None = None,
        source: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        filters = [f"learner_id = {self._q(learner_id)}"]
        if domain:
            filters.append(f"domain = {self._q(domain)}")
        if schema_type:
            filters.append(f"schema_type = {self._q(schema_type)}")
        if source:
            filters.append(f"source = {self._q(source)}")
        where = " AND ".join(filters)
        lim = max(1, min(int(limit), 500))
        off = max(0, int(offset))
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.updated_at DESC), '[]'::json)::text
        FROM (
            SELECT
                id::text AS id, learner_id, domain, schema_type, source,
                source_id, title, structured, summary, tags,
                confidence, verified_by_student,
                valid_until::text AS valid_until,
                created_at::text AS created_at,
                updated_at::text AS updated_at
            FROM si_memory_records
            WHERE {where}
            ORDER BY updated_at DESC
            LIMIT {lim} OFFSET {off}
        ) t;
        """
        return self._query_json_array(sql)

    def search(
        self,
        *,
        learner_id: str,
        query: str,
        domain: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        domain_filter = ""
        if domain:
            domain_filter = f"AND domain = {self._q(domain)}"
        lim = max(1, min(int(limit), 100))
        q_escaped = self._q(f"%{query}%")
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.updated_at DESC), '[]'::json)::text
        FROM (
            SELECT
                id::text AS id, learner_id, domain, schema_type, source,
                source_id, title, structured, summary, tags,
                confidence, verified_by_student,
                valid_until::text AS valid_until,
                created_at::text AS created_at,
                updated_at::text AS updated_at
            FROM si_memory_records
            WHERE learner_id = {self._q(learner_id)}
              AND (summary ILIKE {q_escaped} OR title ILIKE {q_escaped})
              {domain_filter}
            ORDER BY updated_at DESC
            LIMIT {lim}
        ) t;
        """
        return self._query_json_array(sql)

    # ------------------------------------------------------------------
    # Upsert
    # ------------------------------------------------------------------

    def upsert_by_source_id(
        self,
        *,
        learner_id: str,
        domain: str,
        schema_type: str,
        source: str,
        source_id: str,
        title: str,
        structured: dict,
        summary: str,
        tags: list[str],
        confidence: float = 0.8,
        valid_until: str | None = None,
    ) -> dict:
        sql = f"""
        WITH ups AS (
            INSERT INTO si_memory_records (
                learner_id, domain, schema_type, source, source_id,
                title, structured, summary, tags,
                confidence, verified_by_student, valid_until,
                created_at, updated_at
            ) VALUES (
                {self._q(learner_id)},
                {self._q(domain)},
                {self._q(schema_type)},
                {self._q(source)},
                {self._q(source_id)},
                {self._q(title)},
                {self._jsonb(structured)},
                {self._q(summary)},
                {self._text_array(tags)},
                {float(confidence)},
                FALSE,
                {self._ts_or_null(valid_until)},
                NOW(),
                NOW()
            )
            ON CONFLICT (learner_id, source, source_id)
            WHERE source_id IS NOT NULL
            DO UPDATE SET
                domain      = EXCLUDED.domain,
                schema_type = EXCLUDED.schema_type,
                title       = EXCLUDED.title,
                structured  = EXCLUDED.structured,
                summary     = EXCLUDED.summary,
                tags        = EXCLUDED.tags,
                confidence  = EXCLUDED.confidence,
                valid_until = EXCLUDED.valid_until,
                updated_at  = NOW()
            RETURNING *
        )
        SELECT row_to_json(ups)::text FROM ups;
        """
        result = self._query_json_object(sql)
        if result is None:
            raise MemoryStoreError("Upsert failed.")
        return result

    def bulk_upsert(
        self,
        *,
        learner_id: str,
        entries: list[dict],
        batch_size: int = 50,
    ) -> int:
        if not entries:
            return 0
        total = 0
        for i in range(0, len(entries), batch_size):
            batch = entries[i : i + batch_size]
            values_parts = []
            for e in batch:
                source_id = e.get("source_id")
                source_id_sql = self._q(source_id) if source_id else "NULL"
                valid_until = e.get("valid_until")
                values_parts.append(
                    f"({self._q(learner_id)}, "
                    f"{self._q(str(e.get('domain', '')))}, "
                    f"{self._q(str(e.get('schema_type', '')))}, "
                    f"{self._q(str(e.get('source', 'manual')))}, "
                    f"{source_id_sql}, "
                    f"{self._q(str(e.get('title', '')))}, "
                    f"{self._jsonb(e.get('structured') or {})}, "
                    f"{self._q(str(e.get('summary', '')))}, "
                    f"{self._text_array(e.get('tags') or [])}, "
                    f"{float(e.get('confidence', 0.8))}, "
                    f"FALSE, "
                    f"{self._ts_or_null(valid_until)}, "
                    f"NOW(), NOW())"
                )
            values_clause = ",\n".join(values_parts)
            sql = f"""
INSERT INTO si_memory_records (
    learner_id, domain, schema_type, source, source_id,
    title, structured, summary, tags,
    confidence, verified_by_student, valid_until,
    created_at, updated_at
) VALUES
{values_clause}
ON CONFLICT (learner_id, source, source_id)
WHERE source_id IS NOT NULL
DO UPDATE SET
    domain      = EXCLUDED.domain,
    schema_type = EXCLUDED.schema_type,
    title       = EXCLUDED.title,
    structured  = EXCLUDED.structured,
    summary     = EXCLUDED.summary,
    tags        = EXCLUDED.tags,
    confidence  = EXCLUDED.confidence,
    valid_until = EXCLUDED.valid_until,
    updated_at  = NOW();
"""
            self._execute(sql)
            total += len(batch)
        return total

    # ------------------------------------------------------------------
    # Domain-specific queries
    # ------------------------------------------------------------------

    def get_upcoming_deadlines(self, *, learner_id: str, days: int = 14) -> list[dict]:
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.valid_until ASC), '[]'::json)::text
        FROM (
            SELECT
                id::text AS id, learner_id, domain, schema_type, source,
                source_id, title, structured, summary, tags,
                confidence, verified_by_student,
                valid_until::text AS valid_until,
                created_at::text AS created_at,
                updated_at::text AS updated_at
            FROM si_memory_records
            WHERE learner_id = {self._q(learner_id)}
              AND schema_type = 'assignment_deadline'
              AND valid_until IS NOT NULL
              AND valid_until >= NOW()
              AND valid_until <= NOW() + INTERVAL '{int(days)} days'
            ORDER BY valid_until ASC
        ) t;
        """
        return self._query_json_array(sql)

    def get_knowledge_gaps(
        self,
        *,
        learner_id: str,
        course_id: str | None = None,
        resolved: bool = False,
    ) -> list[dict]:
        resolved_str = "true" if resolved else "false"
        course_filter = ""
        if course_id:
            course_filter = f"AND structured->>'course_id' = {self._q(course_id)}"
        sql = f"""
        SELECT COALESCE(json_agg(row_to_json(t) ORDER BY t.updated_at DESC), '[]'::json)::text
        FROM (
            SELECT
                id::text AS id, learner_id, domain, schema_type, source,
                source_id, title, structured, summary, tags,
                confidence, verified_by_student,
                valid_until::text AS valid_until,
                created_at::text AS created_at,
                updated_at::text AS updated_at
            FROM si_memory_records
            WHERE learner_id = {self._q(learner_id)}
              AND schema_type = 'knowledge_gap'
              AND (structured->>'resolved')::boolean IS NOT DISTINCT FROM {resolved_str}::boolean
              {course_filter}
            ORDER BY updated_at DESC
        ) t;
        """
        return self._query_json_array(sql)

    def log_access(
        self,
        *,
        learner_id: str,
        app_id: str,
        action: str,
        domain: str = "",
        record_id: str = "",
        details: str = "",
    ) -> None:
        sql = f"""
        INSERT INTO pmw_access_log (learner_id, app_id, action, bucket_slug, memory_key, details)
        VALUES (
            {self._q(learner_id)},
            {self._q(app_id)},
            {self._q(action)},
            {self._q(domain)},
            {self._q(record_id)},
            {self._q(details)}
        );
        """
        try:
            self._execute(sql)
        except Exception:
            pass  # Never let logging break the main operation

    # ------------------------------------------------------------------
    # Low-level helpers  (identical to postgres_store.py pattern)
    # ------------------------------------------------------------------

    def _execute(self, sql: str) -> None:
        self._run_psql(sql=sql, parse_json=False)

    def _query_json_array(self, sql: str) -> list[dict]:
        out = self._run_psql(sql=sql, parse_json=True)
        if out is None:
            return []
        if isinstance(out, list):
            return [item for item in out if isinstance(item, dict)]
        return []

    def _query_json_object(self, sql: str) -> dict | None:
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
            raise MemoryStoreError(proc.stderr.strip() or "psql command failed")

        text = (proc.stdout or "").strip()
        if not parse_json:
            return text
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise MemoryStoreError(f"Invalid JSON returned by psql: {exc}") from exc

    @staticmethod
    def _q(value: str) -> str:
        escaped = value.replace("'", "''")
        return f"'{escaped}'"

    @staticmethod
    def _text_array(values: list[str]) -> str:
        if not values:
            return "'{}'::text[]"
        items = ",".join(MemoryStore._q(item) for item in values)
        return f"ARRAY[{items}]::text[]"

    @staticmethod
    def _jsonb(value: dict) -> str:
        serialized = json.dumps(value, ensure_ascii=True, sort_keys=True)
        escaped = serialized.replace("'", "''")
        return f"'{escaped}'::jsonb"

    @staticmethod
    def _ts_or_null(value: str | None) -> str:
        if not value:
            return "NULL"
        escaped = str(value).replace("'", "''")
        return f"'{escaped}'::timestamptz"
