from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Any

from backend.cedar_auth import BUCKET_NAMES
from backend.utils import isoformat_utc, utc_now, utc_now_iso


CEDAR_ACTIONS: tuple[str, ...] = ("ListBucket", "GetObject", "PutObject", "DeleteObject")

READ_SCOPE  = "mcp:memory:read"
WRITE_SCOPE = "mcp:memory:write"


def empty_access_profile() -> dict[str, dict[str, bool]]:
    return {bucket: {"read": False, "write": False} for bucket in BUCKET_NAMES}


def _access_profile_memory_types(
    raw_profile: dict[str, Any] | None,
    memory_types: list[str] | tuple[str, ...] | set[str] | None = None,
) -> list[str]:
    ordered = list(BUCKET_NAMES)
    seen = set(ordered)
    if memory_types:
        for mt in memory_types:
            c = str(mt).strip()
            if c and c not in seen:
                ordered.append(c); seen.add(c)
    if isinstance(raw_profile, dict):
        for mt in raw_profile:
            c = str(mt).strip()
            if c and c not in seen:
                ordered.append(c); seen.add(c)
    return ordered


def default_access_profile_from_scopes(scopes: list[str] | tuple[str, ...]) -> dict[str, dict[str, bool]]:
    return default_access_profile_from_scopes_for_memory_types(scopes, BUCKET_NAMES)


def default_access_profile_from_scopes_for_memory_types(
    scopes: list[str] | tuple[str, ...],
    memory_types: list[str] | tuple[str, ...] | set[str],
) -> dict[str, dict[str, bool]]:
    profile = {b: {"read": False, "write": False} for b in memory_types}
    scope_set = set(scopes)
    has_read  = READ_SCOPE in scope_set
    has_write = WRITE_SCOPE in scope_set
    for b in profile:
        profile[b]["read"]  = has_read
        profile[b]["write"] = has_write
    if "mcp:resources:read" in scope_set:
        profile.setdefault("resources", {"read": False, "write": False})["read"] = True
    if "mcp:performance:read" in scope_set:
        profile.setdefault("performance", {"read": False, "write": False})["read"] = True
    return profile


def normalize_access_profile(
    raw_profile: dict[str, Any] | None,
    scopes: list[str] | tuple[str, ...],
    memory_types: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, dict[str, bool]]:
    resolved = _access_profile_memory_types(raw_profile, memory_types)
    if not isinstance(raw_profile, dict):
        return default_access_profile_from_scopes_for_memory_types(scopes, resolved)
    profile = {b: {"read": False, "write": False} for b in resolved}
    for b in resolved:
        entry = raw_profile.get(b)
        if isinstance(entry, dict):
            profile[b]["read"]  = bool(entry.get("read"))
            profile[b]["write"] = bool(entry.get("write"))
    limits = default_access_profile_from_scopes_for_memory_types(scopes, resolved)
    for b in resolved:
        if not limits[b]["read"]:  profile[b]["read"]  = False
        if not limits[b]["write"]: profile[b]["write"] = False
    return profile


def default_cedar_permissions_from_access_profile(
    access_profile: dict[str, dict[str, bool]],
) -> dict[str, dict[str, bool]]:
    return {
        mt: {
            "ListBucket":   bool(e.get("read")),
            "GetObject":    bool(e.get("read")),
            "PutObject":    bool(e.get("write")),
            "DeleteObject": bool(e.get("write")),
        }
        for mt, e in access_profile.items()
    }


def normalize_cedar_permissions(
    raw: dict[str, Any] | None,
    access_profile: dict[str, dict[str, bool]],
) -> dict[str, dict[str, bool]]:
    defaults = default_cedar_permissions_from_access_profile(access_profile)
    if not isinstance(raw, dict):
        return defaults
    normalized: dict[str, dict[str, bool]] = {}
    for mt in _access_profile_memory_types(raw, access_profile.keys()):
        default_entry = defaults.get(mt) or {a: False for a in CEDAR_ACTIONS}
        raw_entry = raw.get(mt)
        entry = {a: bool(default_entry.get(a)) for a in CEDAR_ACTIONS}
        if isinstance(raw_entry, dict):
            for a in CEDAR_ACTIONS:
                if a in raw_entry:
                    entry[a] = bool(raw_entry[a])
        normalized[mt] = entry
    return normalized


@dataclass(slots=True)
class IntegrationGrantRecord:
    grant_id: str
    user_id: str
    client_id: str
    scopes: list[str]
    created_at: str
    updated_at: str
    app_access_profile: dict[str, dict[str, bool]] = field(default_factory=dict)
    cedar_permissions: dict[str, dict[str, bool]] = field(default_factory=dict)
    enabled: bool = True
    last_memory_access_at: str | None = None
    access_expires_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "grant_id": self.grant_id,
            "user_id": self.user_id,
            "client_id": self.client_id,
            "scopes": list(self.scopes),
            "app_access_profile": self.app_access_profile,
            "cedar_permissions": self.cedar_permissions,
            "enabled": self.enabled,
            "last_memory_access_at": self.last_memory_access_at,
            "access_expires_at": self.access_expires_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IntegrationGrantRecord":
        scopes = [str(s) for s in payload.get("scopes") or []]
        ap = normalize_access_profile(payload.get("app_access_profile"), scopes)
        return cls(
            grant_id=str(payload.get("grant_id") or ""),
            user_id=str(payload.get("user_id") or ""),
            client_id=str(payload.get("client_id") or ""),
            scopes=scopes,
            app_access_profile=ap,
            cedar_permissions=normalize_cedar_permissions(payload.get("cedar_permissions"), ap),
            enabled=bool(payload.get("enabled", True)),
            last_memory_access_at=isoformat_utc(payload.get("last_memory_access_at")),
            access_expires_at=isoformat_utc(payload.get("access_expires_at")),
            created_at=str(payload.get("created_at") or utc_now_iso()),
            updated_at=str(payload.get("updated_at") or utc_now_iso()),
        )


class IntegrationGrantStore:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._lock = RLock()
        self._grants: dict[str, IntegrationGrantRecord] = {}
        self._file_mtime: float = 0.0
        self._load()

    def _reload_if_changed(self) -> None:
        """Re-read the file if it has been modified externally since last load."""
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            return
        if mtime > self._file_mtime:
            self._load()

    def upsert(self, *, user_id: str, client_id: str, scopes: list[str]) -> IntegrationGrantRecord:
        from secrets import token_urlsafe
        key = self._key(user_id, client_id)
        now = utc_now_iso()
        normalized = sorted(set(scopes))
        with self._lock:
            existing = self._grants.get(key)
            if existing:
                existing.scopes = normalized
                existing.app_access_profile = normalize_access_profile(existing.app_access_profile, normalized)
                existing.cedar_permissions = normalize_cedar_permissions(existing.cedar_permissions, existing.app_access_profile)
                existing.updated_at = now
                record = existing
            else:
                ap = default_access_profile_from_scopes(normalized)
                record = IntegrationGrantRecord(
                    grant_id=f"grant:{token_urlsafe(10)}",
                    user_id=user_id, client_id=client_id, scopes=normalized,
                    app_access_profile=ap,
                    cedar_permissions=default_cedar_permissions_from_access_profile(ap),
                    created_at=now, updated_at=now,
                )
                self._grants[key] = record
            self._save()
            return record

    def get(self, *, user_id: str, client_id: str) -> IntegrationGrantRecord | None:
        with self._lock:
            self._reload_if_changed()
            return self._grants.get(self._key(user_id, client_id))

    def list(self, *, user_id: str | None = None) -> list[IntegrationGrantRecord]:
        with self._lock:
            self._reload_if_changed()
            values = list(self._grants.values())
        if user_id is None:
            return sorted(values, key=lambda r: (r.user_id, r.client_id))
        return sorted([r for r in values if r.user_id == user_id], key=lambda r: r.client_id)

    def revoke_by_client(self, *, user_id: str, client_id: str) -> bool:
        with self._lock:
            key = self._key(user_id, client_id)
            if key not in self._grants:
                return False
            self._grants.pop(key)
            self._save()
        return True

    def update_access_profile(
        self, *, user_id: str, client_id: str, access_profile: dict[str, Any]
    ) -> IntegrationGrantRecord | None:
        with self._lock:
            record = self._grants.get(self._key(user_id, client_id))
            if record is None:
                return None
            record.app_access_profile = normalize_access_profile(
                access_profile, record.scopes, set(record.app_access_profile) | set(access_profile)
            )
            record.cedar_permissions = normalize_cedar_permissions(record.cedar_permissions, record.app_access_profile)
            record.updated_at = utc_now_iso()
            self._save()
            return record

    def update_management(
        self,
        *,
        user_id: str,
        client_id: str,
        enabled: bool | None = None,
        access_expires_at: str | None = None,
        cedar_permissions: dict[str, Any] | None = None,
    ) -> IntegrationGrantRecord | None:
        with self._lock:
            record = self._grants.get(self._key(user_id, client_id))
            if record is None:
                return None
            if enabled is not None:
                record.enabled = bool(enabled)
            if access_expires_at is not None:
                record.access_expires_at = isoformat_utc(access_expires_at)
            if cedar_permissions is not None:
                record.cedar_permissions = normalize_cedar_permissions(cedar_permissions, record.app_access_profile)
                for mt, entry in record.app_access_profile.items():
                    perm = record.cedar_permissions.get(mt) or {}
                    entry["read"]  = bool(perm.get("ListBucket")) and bool(perm.get("GetObject"))
                    entry["write"] = bool(perm.get("PutObject"))
            record.updated_at = utc_now_iso()
            self._save()
            return record

    def record_memory_access(self, *, user_id: str, client_id: str, accessed_at: str | None = None) -> None:
        with self._lock:
            record = self._grants.get(self._key(user_id, client_id))
            if record:
                record.last_memory_access_at = isoformat_utc(accessed_at) or utc_now_iso()
                record.updated_at = utc_now_iso()
                self._save()

    def _key(self, user_id: str, client_id: str) -> str:
        return f"{user_id}::{client_id}"

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            self._file_mtime = self.path.stat().st_mtime
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        grants = raw.get("grants") if isinstance(raw, dict) else None
        if not isinstance(grants, list):
            return
        for item in grants:
            if not isinstance(item, dict):
                continue
            r = IntegrationGrantRecord.from_dict(item)
            if r.user_id and r.client_id:
                self._grants[self._key(r.user_id, r.client_id)] = r

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": utc_now_iso(),
            "grants": [r.to_dict() for r in self._grants.values()],
        }
        self.path.write_text(json.dumps(payload, indent=2, ensure_ascii=True, sort_keys=True), encoding="utf-8")
