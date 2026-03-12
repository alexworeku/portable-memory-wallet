from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from backend.cedar_auth import BUCKET_NAMES, CedarAuthorizer
from backend.schema import MemoryBucketName
from backend.utils import utc_now_iso


@dataclass(slots=True)
class S3ObjectInfo:
    bucket: MemoryBucketName
    key: str
    etag: str
    size_bytes: int
    updated_at: str


class S3StyleBucketStore:
    def __init__(self, root_path: str, authorizer: CedarAuthorizer | None = None) -> None:
        self.root_path = Path(root_path)
        self.authorizer = authorizer or CedarAuthorizer()
        self.root_path.mkdir(parents=True, exist_ok=True)

    def put_object(
        self,
        *,
        learner_id: str,
        bucket: MemoryBucketName,
        key: str,
        payload: dict[str, Any],
        principal: str,
        metadata: dict[str, Any] | None = None,
    ) -> S3ObjectInfo:
        self._authorize(principal=principal, action="PutObject", bucket=bucket)
        object_path = self._resolve_object_path(learner_id=learner_id, bucket=bucket, key=key)
        object_path.parent.mkdir(parents=True, exist_ok=True)
        now = utc_now_iso()
        body = {
            "bucket": bucket,
            "key": self._normalize_key(key),
            "learner_id": learner_id,
            "updated_at": now,
            "metadata": metadata or {},
            "payload": payload,
        }
        text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        object_path.write_text(text, encoding="utf-8")
        return S3ObjectInfo(
            bucket=bucket,
            key=self._normalize_key(key),
            etag=sha256(text.encode("utf-8")).hexdigest(),
            size_bytes=len(text.encode("utf-8")),
            updated_at=now,
        )

    def get_object(self, *, learner_id: str, bucket: MemoryBucketName, key: str, principal: str) -> dict[str, Any]:
        self._authorize(principal=principal, action="GetObject", bucket=bucket)
        object_path = self._resolve_object_path(learner_id=learner_id, bucket=bucket, key=key)
        if not object_path.exists():
            raise FileNotFoundError(f"Object not found: {bucket}/{self._normalize_key(key)}")
        return json.loads(object_path.read_text(encoding="utf-8"))

    def list_objects(
        self, *, learner_id: str, bucket: MemoryBucketName, principal: str, prefix: str | None = None
    ) -> list[str]:
        self._authorize(principal=principal, action="ListBucket", bucket=bucket)
        bucket_dir = self._bucket_dir(learner_id=learner_id, bucket=bucket)
        if not bucket_dir.exists():
            return []
        keys: list[str] = []
        for path in bucket_dir.rglob("*.json"):
            relative = path.relative_to(bucket_dir).as_posix()
            if prefix and not relative.startswith(prefix.lstrip("/")):
                continue
            keys.append(relative)
        return sorted(keys)

    def delete_object(self, *, learner_id: str, bucket: MemoryBucketName, key: str, principal: str) -> bool:
        self._authorize(principal=principal, action="DeleteObject", bucket=bucket)
        object_path = self._resolve_object_path(learner_id=learner_id, bucket=bucket, key=key)
        if not object_path.exists():
            return False
        object_path.unlink()
        return True

    def clear_learner_namespace(self, *, learner_id: str, principal: str) -> None:
        for bucket in BUCKET_NAMES:
            if not self.authorizer.is_allowed(principal=principal, action="DeleteObject", bucket=bucket):
                continue
            bucket_dir = self._bucket_dir(learner_id=learner_id, bucket=bucket)
            if bucket_dir.exists():
                for path in bucket_dir.rglob("*.json"):
                    path.unlink()

    def _authorize(self, *, principal: str, action: str, bucket: MemoryBucketName) -> None:
        self.authorizer.authorize(principal=principal, action=action, bucket=bucket)

    def _bucket_dir(self, *, learner_id: str, bucket: MemoryBucketName) -> Path:
        return self.root_path / learner_id / bucket

    def _resolve_object_path(self, *, learner_id: str, bucket: MemoryBucketName, key: str) -> Path:
        normalized = self._normalize_key(key)
        path = self._bucket_dir(learner_id=learner_id, bucket=bucket) / normalized
        resolved = path.resolve()
        bucket_root = self._bucket_dir(learner_id=learner_id, bucket=bucket).resolve()
        if resolved != bucket_root and bucket_root not in resolved.parents:
            raise ValueError("Invalid object key path traversal attempt")
        return resolved

    @staticmethod
    def _normalize_key(key: str) -> str:
        candidate = key.strip().lstrip("/")
        if not candidate:
            raise ValueError("Object key is required")
        if candidate in {".", ".."} or "/../" in f"/{candidate}/":
            raise ValueError("Invalid object key")
        if not candidate.endswith(".json"):
            candidate = f"{candidate}.json"
        return candidate
