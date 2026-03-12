from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import timedelta
from typing import Any, cast

from backend.cedar_auth import BUCKET_NAMES, CedarAuthorizer
from backend.grant_store import CEDAR_ACTIONS, IntegrationGrantStore, normalize_access_profile, normalize_cedar_permissions
from backend.postgres_store import PMWPostgresStore
from backend.schema import MemoryBucketName
from backend.s3_store import S3StyleBucketStore
from backend.utils import isoformat_utc, parse_iso_utc, truncate_text, utc_now, utc_now_iso


VECTOR_DIMS = 48
NON_ALNUM = re.compile(r"[^a-z0-9]+", re.IGNORECASE)
ADD_PATTERN = re.compile(r"^(?:add|save)\s+to\s+([a-z_ ]+)\s*[:\-]\s*(.+)$", re.IGNORECASE)
ADD_ALT_PATTERN = re.compile(r"^(?:add|save)\s+(.+)\s+to\s+([a-z_ ]+)$", re.IGNORECASE)
UPDATE_PATTERN = re.compile(r"^(?:update|edit)\s+([a-z_ ]+)\s+(\S+)\s*[:\-]\s*(.+)$", re.IGNORECASE)
DELETE_PATTERN = re.compile(r"^(?:delete|remove)\s+([a-z_ ]+)\s+(\S+)$", re.IGNORECASE)
SEARCH_PATTERN = re.compile(r"^search\s+(.+?)(?:\s+in\s+([a-z_ ]+))?$", re.IGNORECASE)
MEMORY_TYPE_LABELS: dict[str, str] = {
    "goals": "Learning Goals",
    "progress": "Learning Progress",
    "performance": "Performance History",
    "preferences": "Learning Preferences",
    "constraints_context": "Study Context",
    "resources": "Saved Materials",
}


class PMWWalletError(RuntimeError):
    """Raised for PMW wallet validation and operation errors."""


class PMWWalletService:
    """Portable Memory Wallet over Cedar authorization with relational + S3 demo backends."""

    def __init__(
        self,
        *,
        learner_id: str,
        owner_user_id: str,
        principal: str,
        object_store: S3StyleBucketStore | None,
        cedar_authorizer: CedarAuthorizer,
        grant_store: IntegrationGrantStore,
        relational_store: PMWPostgresStore | None = None,
    ) -> None:
        self.learner_id = learner_id
        self.owner_user_id = owner_user_id
        self.principal = principal
        self.object_store = object_store
        self.cedar_authorizer = cedar_authorizer
        self.grant_store = grant_store
        self.relational_store = relational_store
        if self.relational_store is None and self.object_store is None:
            raise PMWWalletError("PMW storage backend is required.")

    def list_buckets(self) -> list[dict[str, Any]]:
        if self.relational_store is not None:
            raw = self.relational_store.list_buckets(learner_id=self.learner_id)
            items: list[dict[str, Any]] = []
            for row in raw:
                memory_type = str(row.get("memory_type") or "")
                if not memory_type:
                    continue
                can_read = self._is_allowed("ListBucket", memory_type) and self._is_allowed("GetObject", memory_type)
                can_write = self._is_allowed("PutObject", memory_type)
                can_delete = self._is_allowed("DeleteObject", memory_type)
                items.append(
                    {
                        "memory_type": memory_type,
                        "name": str(row.get("name") or _memory_type_label(memory_type)),
                        "description": str(row.get("description") or ""),
                        "item_count": int(row.get("item_count") or 0),
                        "created_at": row.get("created_at"),
                        "updated_at": row.get("updated_at"),
                        "access": {
                            "view": can_read,
                            "save": can_write,
                            "remove": can_delete,
                        },
                    }
                )
            return items

        assert self.object_store is not None
        items: list[dict[str, Any]] = []
        for bucket in BUCKET_NAMES:
            can_read = self._is_allowed("ListBucket", bucket) and self._is_allowed("GetObject", bucket)
            can_write = self._is_allowed("PutObject", bucket)
            can_delete = self._is_allowed("DeleteObject", bucket)
            count = 0
            if can_read:
                count = len(
                    self.object_store.list_objects(
                        learner_id=self.learner_id,
                        bucket=bucket,
                        principal=self.principal,
                    )
                )
            items.append(
                {
                    "memory_type": bucket,
                    "name": _memory_type_label(bucket),
                    "description": "",
                    "item_count": count,
                    "access": {
                        "view": can_read,
                        "save": can_write,
                        "remove": can_delete,
                    },
                }
            )
        return items

    def create_bucket(self, *, name: str, description: str, slug: str | None = None) -> dict[str, Any]:
        if self.relational_store is None:
            raise PMWWalletError("Dynamic bucket creation requires PostgreSQL-backed PMW storage.")
        if not self._is_allowed("PutObject", "goals"):
            raise PermissionError("You do not have permission to create new memory types.")
        created = self.relational_store.create_bucket(
            learner_id=self.learner_id,
            name=name,
            description=description,
            bucket_slug=slug,
        )
        memory_type = str(created.get("memory_type") or "")
        return {
            "memory_type": memory_type,
            "name": str(created.get("name") or _memory_type_label(memory_type)),
            "description": str(created.get("description") or ""),
            "item_count": int(created.get("item_count") or 0),
            "created_at": created.get("created_at"),
            "updated_at": created.get("updated_at"),
            "access": {
                "view": self._is_allowed("GetObject", memory_type),
                "save": self._is_allowed("PutObject", memory_type),
                "remove": self._is_allowed("DeleteObject", memory_type),
            },
        }

    def delete_bucket(self, *, bucket: str, confirmation_text: str) -> bool:
        if self.relational_store is None:
            raise PMWWalletError("Dynamic bucket deletion requires PostgreSQL-backed PMW storage.")
        bucket_slug = self._resolve_bucket(bucket)
        bucket_info = self.relational_store.get_bucket(learner_id=self.learner_id, bucket_slug=bucket_slug)
        if bucket_info is None:
            raise FileNotFoundError("Memory type not found.")
        expected = str(bucket_info.get("name") or bucket_slug)
        if confirmation_text.strip() != expected:
            raise PMWWalletError(f"Confirmation text must match exactly: {expected}")
        if not self._is_allowed("DeleteObject", bucket_slug):
            raise PermissionError("You do not have permission to remove this memory type.")
        return self.relational_store.delete_bucket(learner_id=self.learner_id, bucket_slug=bucket_slug)

    def list_latest_memory(self, *, bucket: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        if self.relational_store is not None:
            bucket_slug = self._resolve_bucket(bucket) if bucket else None
            rows = self.relational_store.list_latest_memories(
                learner_id=self.learner_id,
                bucket_slug=bucket_slug,
                limit=limit,
            )
            filtered: list[dict[str, Any]] = []
            for row in rows:
                memory_type = str(row.get("memory_type") or "")
                if not self._is_allowed("GetObject", memory_type):
                    continue
                filtered.append(self._record_view_from_relational(row))
            return filtered

        # Legacy S3 mode fallback.
        all_items: list[dict[str, Any]] = []
        target_buckets = [self._resolve_bucket(bucket)] if bucket else list(BUCKET_NAMES)
        for item in target_buckets:
            try:
                all_items.extend(self.list_objects(bucket=item))
            except PermissionError:
                continue
        all_items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
        return all_items[: max(1, min(limit, 200))]

    def list_objects(self, *, bucket: str, prefix: str | None = None) -> list[dict[str, Any]]:
        bucket_slug = self._resolve_bucket(bucket)
        if self.relational_store is not None:
            if not self._is_allowed("ListBucket", bucket_slug) or not self._is_allowed("GetObject", bucket_slug):
                raise PermissionError("You do not have permission to view this memory type.")
            rows = self.relational_store.list_memories(
                learner_id=self.learner_id,
                bucket_slug=bucket_slug,
                prefix=prefix,
            )
            return [self._record_view_from_relational(row) for row in rows]

        assert self.object_store is not None
        bucket_name = cast(MemoryBucketName, bucket_slug)
        keys = self.object_store.list_objects(
            learner_id=self.learner_id,
            bucket=bucket_name,
            principal=self.principal,
            prefix=prefix,
        )
        objects: list[dict[str, Any]] = []
        for key in keys:
            record = self.object_store.get_object(
                learner_id=self.learner_id,
                bucket=bucket_name,
                key=key,
                principal=self.principal,
            )
            objects.append(self._record_view(record))
        objects.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
        return objects

    def get_object(self, *, bucket: str, key: str) -> dict[str, Any]:
        bucket_slug = self._resolve_bucket(bucket)
        if self.relational_store is not None:
            if not self._is_allowed("GetObject", bucket_slug):
                raise PermissionError("You do not have permission to view this memory type.")
            row = self.relational_store.get_memory(
                learner_id=self.learner_id,
                bucket_slug=bucket_slug,
                memory_key=key,
            )
            if row is None:
                raise FileNotFoundError(f"Memory entry not found: {bucket_slug}/{key}")
            return self._record_view_from_relational(row)

        assert self.object_store is not None
        bucket_name = cast(MemoryBucketName, bucket_slug)
        record = self.object_store.get_object(
            learner_id=self.learner_id,
            bucket=bucket_name,
            key=key,
            principal=self.principal,
        )
        return self._record_view(record)

    def put_text_object(
        self,
        *,
        bucket: str,
        text: str,
        key: str | None = None,
        title: str | None = None,
        tags: list[str] | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        bucket_slug = self._resolve_bucket(bucket)
        memory_text = text.strip()
        if not memory_text:
            raise PMWWalletError("Memory text is required.")
        memory_title = (title or "").strip() or _default_title(memory_text)

        if self.relational_store is not None:
            if not self._is_allowed("PutObject", bucket_slug):
                raise PermissionError("You do not have permission to save in this memory type.")
            row = self.relational_store.upsert_memory(
                learner_id=self.learner_id,
                bucket_slug=bucket_slug,
                memory_key=key,
                title=memory_title,
                content_text=memory_text,
                tags=[item.strip() for item in (tags or []) if item.strip()],
                attributes=attributes or {},
                source="manual",
            )
            return self._record_view_from_relational(row)

        assert self.object_store is not None
        bucket_name = cast(MemoryBucketName, bucket_slug)
        object_key = key.strip() if key else self._build_auto_key(memory_title)
        payload = {
            "title": memory_title,
            "text": memory_text,
            "tags": [item.strip() for item in (tags or []) if item.strip()],
            "attributes": attributes or {},
            "updated_by": self.owner_user_id,
            "updated_at": utc_now_iso(),
        }
        embedding = _text_embedding(f"{memory_title}\n{memory_text}")
        self.object_store.put_object(
            learner_id=self.learner_id,
            bucket=bucket_name,
            key=object_key,
            payload=payload,
            principal=self.principal,
            metadata={
                "source": "manual",
                "embedding_model": "pmw-hash-v1",
                "embedding": embedding,
            },
        )
        return self.get_object(bucket=bucket_slug, key=object_key)

    def delete_object(self, *, bucket: str, key: str) -> bool:
        bucket_slug = self._resolve_bucket(bucket)
        if self.relational_store is not None:
            if not self._is_allowed("DeleteObject", bucket_slug):
                raise PermissionError("You do not have permission to remove this memory entry.")
            return self.relational_store.delete_memory(
                learner_id=self.learner_id,
                bucket_slug=bucket_slug,
                memory_key=key,
            )

        assert self.object_store is not None
        bucket_name = cast(MemoryBucketName, bucket_slug)
        return self.object_store.delete_object(
            learner_id=self.learner_id,
            bucket=bucket_name,
            key=key,
            principal=self.principal,
        )

    def semantic_search(
        self,
        *,
        query: str,
        buckets: list[str] | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        text = query.strip()
        if not text:
            raise PMWWalletError("Search query is required.")

        if self.relational_store is not None:
            allowed_buckets = self._searchable_bucket_slugs(buckets)
            results = self.relational_store.semantic_search(
                learner_id=self.learner_id,
                query=text,
                bucket_slugs=allowed_buckets,
                limit=limit,
            )
            return {
                "query": text,
                "limit": max(1, min(limit, 50)),
                "results": [self._record_view_from_relational(item) | {"score": item.get("score", 0.0)} for item in results],
            }

        assert self.object_store is not None
        search_buckets = [cast(MemoryBucketName, self._resolve_bucket(item)) for item in (buckets or list(BUCKET_NAMES))]
        query_embedding = _text_embedding(text)
        scored: list[dict[str, Any]] = []
        for bucket in search_buckets:
            if not self._is_allowed("ListBucket", bucket):
                continue
            if not self._is_allowed("GetObject", bucket):
                continue
            keys = self.object_store.list_objects(
                learner_id=self.learner_id,
                bucket=bucket,
                principal=self.principal,
            )
            for key in keys:
                record = self.object_store.get_object(
                    learner_id=self.learner_id,
                    bucket=bucket,
                    key=key,
                    principal=self.principal,
                )
                payload = record.get("payload") or {}
                plain_text = _plain_text(payload)
                embedding = _embedding_from_record(record, fallback_text=plain_text)
                score = _cosine_similarity(query_embedding, embedding)
                item = self._record_view(record)
                item["score"] = round(score, 4)
                scored.append(item)
        scored.sort(key=lambda item: item.get("score") or 0.0, reverse=True)
        top_n = max(1, min(limit, 30))
        return {
            "query": text,
            "limit": top_n,
            "results": scored[:top_n],
        }

    def connected_apps(self) -> list[dict[str, Any]]:
        records = self.grant_store.list(user_id=self.owner_user_id)
        return [self._connected_app_view(record.to_dict()) for record in records]

    def connected_app(self, *, app_id: str) -> dict[str, Any] | None:
        record = self.grant_store.get(user_id=self.owner_user_id, client_id=app_id)
        if record is None:
            return None
        return self._connected_app_view(record.to_dict())

    def app_memories(
        self,
        *,
        app_id: str,
        limit: int = 40,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        app = self.connected_app(app_id=app_id)
        if app is None:
            raise FileNotFoundError("Connected app not found.")
        allowed_memory_types = {
            str(item.get("memory_type") or "")
            for item in app.get("access") or []
            if bool(item.get("can_view"))
        }
        if not allowed_memory_types:
            return []
        scan_limit = max(120, min(limit * 6, 400))
        rows = self.list_latest_memory(limit=scan_limit)
        text_query = (query or "").strip().lower()
        filtered: list[dict[str, Any]] = []
        for row in rows:
            memory_type = str(row.get("memory_type") or "")
            if memory_type not in allowed_memory_types:
                continue
            if text_query:
                hay = f"{row.get('plain_text') or ''} {row.get('short_summary') or ''}".lower()
                if text_query not in hay:
                    continue
            filtered.append(row)
            if len(filtered) >= max(1, min(limit, 200)):
                break
        return filtered

    def revoke_app(self, *, app_id: str) -> bool:
        return self.grant_store.revoke_by_client(user_id=self.owner_user_id, client_id=app_id)

    def update_app_access(
        self,
        *,
        app_id: str,
        access: dict[str, Any] | None = None,
        enabled: bool | None = None,
        cedar_permissions: dict[str, Any] | None = None,
        access_duration_days: int | None = None,
        access_expires_at: str | None = None,
    ) -> dict[str, Any] | None:
        updated = None
        if access is not None:
            updated = self.grant_store.update_access_profile(
                user_id=self.owner_user_id,
                client_id=app_id,
                access_profile=access,
            )
        resolved_expiry = access_expires_at
        if access_duration_days is not None:
            if access_duration_days <= 0:
                resolved_expiry = ""
            else:
                resolved_expiry = isoformat_utc(utc_now() + timedelta(days=access_duration_days))
        if enabled is not None or cedar_permissions is not None or access_duration_days is not None or access_expires_at is not None:
            updated = self.grant_store.update_management(
                user_id=self.owner_user_id,
                client_id=app_id,
                enabled=enabled,
                access_expires_at=resolved_expiry,
                cedar_permissions=cedar_permissions,
            )
        if updated is None:
            return None
        return self._connected_app_view(updated.to_dict())

    def execute_nl_command(self, *, command: str) -> dict[str, Any]:
        text = command.strip()
        if not text:
            raise PMWWalletError("Command is required.")

        matched = ADD_PATTERN.match(text)
        if matched:
            bucket, memory_text = matched.groups()
            view = self.put_text_object(bucket=bucket, text=memory_text)
            return {
                "action": "add",
                "bucket": view.get("memory_type") or bucket,
                "object": view,
                "message": f"Saved in {self._memory_type_name(str(view.get('memory_type') or bucket))}.",
            }

        matched = ADD_ALT_PATTERN.match(text)
        if matched:
            memory_text, bucket = matched.groups()
            view = self.put_text_object(bucket=bucket, text=_unquote(memory_text))
            return {
                "action": "add",
                "bucket": view.get("memory_type") or bucket,
                "object": view,
                "message": f"Saved in {self._memory_type_name(str(view.get('memory_type') or bucket))}.",
            }

        matched = UPDATE_PATTERN.match(text)
        if matched:
            bucket, key, memory_text = matched.groups()
            existing = self.get_object(bucket=bucket, key=key)
            payload = existing.get("payload") or {}
            title = str(payload.get("title") or "").strip() or None
            tags = payload.get("tags") if isinstance(payload.get("tags"), list) else []
            attributes = payload.get("attributes") if isinstance(payload.get("attributes"), dict) else {}
            view = self.put_text_object(
                bucket=bucket,
                key=key,
                text=memory_text,
                title=title,
                tags=[str(item) for item in tags],
                attributes=attributes,
            )
            return {
                "action": "update",
                "bucket": view.get("memory_type") or bucket,
                "object": view,
                "message": "Updated your saved note.",
            }

        matched = DELETE_PATTERN.match(text)
        if matched:
            bucket, key = matched.groups()
            deleted = self.delete_object(bucket=bucket, key=key)
            return {
                "action": "delete",
                "bucket": self._resolve_bucket(bucket),
                "key": key,
                "deleted": deleted,
                "message": "Removed the saved note." if deleted else "That saved note was not found.",
            }

        matched = SEARCH_PATTERN.match(text)
        if matched:
            query, bucket = matched.groups()
            result = self.semantic_search(query=query, buckets=[bucket] if bucket else None, limit=8)
            return {
                "action": "search",
                "query": query,
                "result": result,
                "message": f"Found {len(result['results'])} match(es).",
            }

        raise PMWWalletError(
            "Unsupported command. Try: "
            "'add to goals: ...', 'update goals <key>: ...', "
            "'remove goals <key>', or 'search <query> in goals'."
        )

    def _build_auto_key(self, title: str) -> str:
        stamp = utc_now_iso().replace("-", "").replace(":", "").replace("T", "_").replace("Z", "")
        return f"manual/{_slug(title)}-{stamp}.json"

    def _is_allowed(self, action: str, bucket: str) -> bool:
        return self.cedar_authorizer.is_allowed(
            principal=self.principal,
            action=cast(Any, action),
            bucket=cast(Any, bucket),
        )

    def _searchable_bucket_slugs(self, requested: list[str] | None) -> list[str] | None:
        known = {item["memory_type"]: item for item in self.list_buckets()}
        if not requested:
            allowed = [slug for slug in known if self._is_allowed("GetObject", slug)]
            return allowed
        resolved: list[str] = []
        for bucket in requested:
            slug = self._resolve_bucket(bucket)
            if slug in known and self._is_allowed("GetObject", slug):
                resolved.append(slug)
        return resolved

    def _resolve_bucket(self, value: str | None) -> str:
        if not value:
            raise PMWWalletError("Memory type is required.")
        lowered = value.strip().lower().replace("-", "_")
        lowered = re.sub(r"\s+", "_", lowered)
        alias_map: dict[str, str] = {
            "learning_goals": "goals",
            "learning_progress": "progress",
            "performance_history": "performance",
            "learning_preferences": "preferences",
            "study_context": "constraints_context",
            "saved_materials": "resources",
        }
        lowered = alias_map.get(lowered, lowered)

        if self.relational_store is None:
            if lowered not in BUCKET_NAMES:
                raise PMWWalletError(f"Unknown memory type: {value!r}")
            return lowered

        buckets = self.relational_store.list_buckets(learner_id=self.learner_id)
        by_slug = {str(item.get("memory_type") or ""): item for item in buckets}
        by_name = {
            re.sub(r"\s+", "_", str(item.get("name") or "").strip().lower()): str(item.get("memory_type") or "")
            for item in buckets
            if item.get("name")
        }
        if lowered in by_slug:
            return lowered
        if lowered in by_name:
            return by_name[lowered]
        raise PMWWalletError(f"Unknown memory type: {value!r}")

    def _memory_type_name(self, bucket_slug: str) -> str:
        if self.relational_store is not None:
            bucket = self.relational_store.get_bucket(learner_id=self.learner_id, bucket_slug=bucket_slug)
            if bucket and bucket.get("name"):
                return str(bucket["name"])
        return _memory_type_label(bucket_slug)

    def _available_memory_types(self) -> list[str]:
        if self.relational_store is not None:
            buckets = self.relational_store.list_buckets(learner_id=self.learner_id)
            memory_types = [str(item.get("memory_type") or "").strip() for item in buckets]
            return [item for item in memory_types if item]
        return list(BUCKET_NAMES)

    def _record_view_from_relational(self, record: dict[str, Any]) -> dict[str, Any]:
        memory_type = str(record.get("memory_type") or "")
        title = str(record.get("title") or "").strip() or "Saved note"
        plain_text = str(record.get("plain_text") or "")
        tags = record.get("tags") if isinstance(record.get("tags"), list) else []
        attributes = record.get("attributes") if isinstance(record.get("attributes"), dict) else {}
        updated_at = record.get("updated_at")
        source = str(record.get("source") or "manual")
        changed_by = _changed_by_label(source)
        short_summary = _short_summary(plain_text or title)
        return {
            "memory_type": memory_type,
            "memory_type_name": str(record.get("memory_type_name") or self._memory_type_name(memory_type)),
            "entry_id": str(record.get("entry_id") or record.get("key") or ""),
            "key": str(record.get("key") or record.get("entry_id") or ""),
            "title": title,
            "updated_at": updated_at,
            "plain_text": plain_text,
            "short_summary": short_summary,
            "changed_by": changed_by,
            "payload": {
                "title": title,
                "text": plain_text,
                "tags": [str(item) for item in tags],
                "attributes": attributes,
                "updated_by": self.owner_user_id,
                "updated_at": updated_at,
            },
            "metadata": {
                "source": source,
                "embedding_model": record.get("embedding_model") or "pmw-hash-v2",
            },
            "vector_dims": int(record.get("vector_dims") or 0),
        }

    def _record_view(self, record: dict[str, Any]) -> dict[str, Any]:
        payload = record.get("payload") or {}
        metadata = record.get("metadata") or {}
        embedding = metadata.get("embedding")
        vector_dims = len(embedding) if isinstance(embedding, list) else 0
        memory_type = str(record.get("bucket") or "")
        key = str(record.get("key") or "")
        plain_text = _plain_text(payload)
        title = str(payload.get("title") or "").strip() or _default_title(plain_text)
        source = str(metadata.get("source") or "manual")
        changed_by = _changed_by_label(source)
        short_summary = _short_summary(plain_text or title)
        return {
            "memory_type": memory_type,
            "memory_type_name": _memory_type_label(memory_type),
            "entry_id": key,
            "key": key,
            "title": title,
            "updated_at": record.get("updated_at"),
            "plain_text": plain_text,
            "short_summary": short_summary,
            "changed_by": changed_by,
            "payload": payload,
            "metadata": {
                "source": source,
                "embedding_model": metadata.get("embedding_model"),
            },
            "vector_dims": vector_dims,
        }

    def _connected_app_view(self, record: dict[str, Any]) -> dict[str, Any]:
        client_id = str(record.get("client_id") or "")
        scopes = [str(item) for item in record.get("scopes") or []]
        memory_types = self._available_memory_types()
        access_profile = normalize_access_profile(
            cast(dict[str, Any] | None, record.get("app_access_profile")),
            scopes,
            memory_types,
        )
        cedar_permissions = normalize_cedar_permissions(
            cast(dict[str, Any] | None, record.get("cedar_permissions")),
            access_profile,
        )
        access_items: list[dict[str, Any]] = []
        permission_items: list[dict[str, Any]] = []
        can_view_labels: list[str] = []
        can_save_labels: list[str] = []
        for memory_type in memory_types:
            entry = access_profile.get(memory_type) or {}
            can_view = bool(entry.get("read"))
            can_save = bool(entry.get("write"))
            label = _memory_type_label(memory_type)
            if can_view:
                can_view_labels.append(label)
            if can_save:
                can_save_labels.append(label)
            access_items.append(
                {
                    "memory_type": memory_type,
                    "label": label,
                    "can_view": can_view,
                    "can_save": can_save,
                }
            )
            permission_entry = cedar_permissions.get(memory_type) or {}
            for action in CEDAR_ACTIONS:
                permission_items.append(
                    {
                        "permission_id": f"{memory_type}:{action}",
                        "memory_type": memory_type,
                        "memory_label": label,
                        "action": action,
                        "label": _cedar_permission_label(action, label),
                        "allowed": bool(permission_entry.get(action)),
                    }
                )
        summary_parts: list[str] = []
        if can_view_labels:
            summary_parts.append("Can view " + ", ".join(can_view_labels[:3]) + ("..." if len(can_view_labels) > 3 else ""))
        if can_save_labels:
            summary_parts.append("Can save to " + ", ".join(can_save_labels[:3]) + ("..." if len(can_save_labels) > 3 else ""))
        if not summary_parts:
            summary_parts.append("No current access")
        access_expires_at = isoformat_utc(record.get("access_expires_at"))
        expires_at = parse_iso_utc(access_expires_at)
        is_expired = bool(expires_at and expires_at <= utc_now())
        return {
            "app_id": client_id,
            "app_name": _friendly_app_name(client_id),
            "enabled": bool(record.get("enabled", True)),
            "connected_on": isoformat_utc(record.get("created_at")),
            "last_memory_access_at": isoformat_utc(record.get("last_memory_access_at")),
            "access_expires_at": access_expires_at,
            "is_expired": is_expired,
            "updated_at": record.get("updated_at"),
            "access": access_items,
            "cedar_permissions": permission_items,
            "scope_labels": [_friendly_scope_label(item) for item in scopes],
            "access_summary": ". ".join(summary_parts),
        }


def _memory_type_label(memory_type: str) -> str:
    return MEMORY_TYPE_LABELS.get(memory_type, memory_type.replace("_", " ").title())


def _friendly_app_name(client_id: str) -> str:
    if client_id in {"pmw-chat-ui", "createai-chatbot"}:
        return "CreateAI Chatbot"
    cleaned = client_id.strip().replace("_", " ").replace("-", " ")
    if not cleaned:
        return "Connected App"
    words = [token for token in cleaned.split() if token]
    if not words:
        return "Connected App"
    return " ".join(word.capitalize() for word in words[:6])


def _friendly_scope_label(scope: str) -> str:
    labels = {
        "mcp:memory:read": "Read memory",
        "mcp:memory:write": "Write memory",
        "mcp:resources:read": "Read saved materials",
        "mcp:performance:read": "Read performance history",
    }
    return labels.get(scope, scope)


def _cedar_permission_label(action: str, memory_label: str) -> str:
    labels = {
        "ListBucket": f"See items in {memory_label}",
        "GetObject": f"Open items in {memory_label}",
        "PutObject": f"Save items in {memory_label}",
        "DeleteObject": f"Delete items in {memory_label}",
    }
    return labels.get(action, f"{action} in {memory_label}")


def _slug(value: str) -> str:
    candidate = NON_ALNUM.sub("-", value.lower()).strip("-")
    if not candidate:
        return "memory"
    return candidate[:40]


def _default_title(text: str) -> str:
    lines = text.strip().splitlines()
    sentence = lines[0] if lines else "Saved note"
    return truncate_text(sentence, 80)


def _plain_text(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        preferred = ("title", "text", "description", "notes", "topic", "status", "due_at", "url")
        parts: list[str] = []
        for key in preferred:
            value = payload.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if not text:
                continue
            parts.append(f"{key}: {text}")
        if parts:
            return "\n".join(parts)
        compact = {key: value for key, value in payload.items() if key not in {"provenance", "embedding"}}
        return json.dumps(compact, ensure_ascii=True, sort_keys=True)
    return str(payload)


def _embedding_from_record(record: dict[str, Any], *, fallback_text: str) -> list[float]:
    metadata = record.get("metadata") or {}
    embedding = metadata.get("embedding")
    if isinstance(embedding, list) and embedding and all(isinstance(item, (int, float)) for item in embedding):
        return [float(item) for item in embedding]
    return _text_embedding(fallback_text)


def _text_embedding(text: str, *, dims: int = VECTOR_DIMS) -> list[float]:
    vector = [0.0 for _ in range(dims)]
    tokens = [token for token in NON_ALNUM.sub(" ", text.lower()).split() if token]
    if not tokens:
        return vector
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        idx = digest[0] % dims
        sign = 1.0 if digest[1] % 2 == 0 else -1.0
        weight = 1.0 + (digest[2] / 255.0)
        vector[idx] += sign * weight
    norm = math.sqrt(sum(item * item for item in vector))
    if norm <= 0:
        return vector
    return [item / norm for item in vector]


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right:
        return 0.0
    size = min(len(left), len(right))
    dot = sum(left[index] * right[index] for index in range(size))
    left_norm = math.sqrt(sum(item * item for item in left[:size]))
    right_norm = math.sqrt(sum(item * item for item in right[:size]))
    if left_norm <= 0 or right_norm <= 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _unquote(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    return text


def _short_summary(text: str) -> str:
    words = [item for item in NON_ALNUM.sub(" ", text).split() if item]
    if not words:
        return "No summary."
    trimmed = words[:9]
    summary = " ".join(trimmed)
    if summary and summary[-1] not in {".", "!", "?"}:
        summary += "."
    return summary


def _changed_by_label(source: str) -> str:
    normalized = source.strip().lower()
    if normalized in {"", "manual", "pmw_wallet", "user"}:
        return "manual"
    if normalized.startswith("mcp.") or normalized.startswith("mcp_"):
        return "CreateAI Chatbot"
    if normalized.startswith("createai"):
        return "CreateAI Chatbot"
    return source.strip()
