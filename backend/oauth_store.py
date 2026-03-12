"""
OAuth 2.0 authorization code + access token store.

Auth codes are kept in-memory (short-lived, 10 min).
Access tokens are persisted to a JSON file (30-day TTL).
PKCE (S256) is required for all authorization code flows.
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from threading import RLock
from typing import Any


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass(slots=True)
class AuthCode:
    code: str
    client_id: str
    redirect_uri: str
    code_challenge: str         # base64url(sha256(verifier))
    scopes: list[str]
    cedar_permissions: dict[str, dict[str, bool]]   # {bucket: {action: bool}}
    expires_at: datetime

    def is_expired(self) -> bool:
        return _utc_now() >= self.expires_at

    def verify_pkce(self, code_verifier: str) -> bool:
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return expected == self.code_challenge


@dataclass(slots=True)
class AccessToken:
    token: str
    client_id: str
    user_id: str
    scopes: list[str]
    cedar_permissions: dict[str, dict[str, bool]]
    created_at: str
    expires_at: str

    def is_expired(self) -> bool:
        dt = _parse_iso(self.expires_at)
        return bool(dt and _utc_now() >= dt)

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "client_id": self.client_id,
            "user_id": self.user_id,
            "scopes": self.scopes,
            "cedar_permissions": self.cedar_permissions,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AccessToken":
        return cls(
            token=str(d.get("token") or ""),
            client_id=str(d.get("client_id") or ""),
            user_id=str(d.get("user_id") or ""),
            scopes=[str(s) for s in d.get("scopes") or []],
            cedar_permissions=d.get("cedar_permissions") or {},
            created_at=str(d.get("created_at") or ""),
            expires_at=str(d.get("expires_at") or ""),
        )


class OAuthStore:
    TOKEN_TTL_DAYS = 30
    CODE_TTL_MINUTES = 10

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._lock = RLock()
        self._codes: dict[str, AuthCode] = {}
        self._tokens: dict[str, AccessToken] = {}
        self._load()

    # ------------------------------------------------------------------
    # Auth code
    # ------------------------------------------------------------------

    def create_auth_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        scopes: list[str],
        cedar_permissions: dict[str, dict[str, bool]],
    ) -> str:
        code = token_urlsafe(32)
        expires_at = _utc_now() + timedelta(minutes=self.CODE_TTL_MINUTES)
        auth_code = AuthCode(
            code=code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            scopes=sorted(set(scopes)),
            cedar_permissions=cedar_permissions,
            expires_at=expires_at,
        )
        with self._lock:
            self._purge_expired_codes()
            self._codes[code] = auth_code
        return code

    def exchange_code(
        self,
        *,
        code: str,
        client_id: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> AuthCode | None:
        with self._lock:
            auth_code = self._codes.get(code)
            if auth_code is None:
                return None
            if auth_code.is_expired():
                del self._codes[code]
                return None
            if auth_code.client_id != client_id:
                return None
            if auth_code.redirect_uri != redirect_uri:
                return None
            if not auth_code.verify_pkce(code_verifier):
                return None
            del self._codes[code]
            return auth_code

    # ------------------------------------------------------------------
    # Access token
    # ------------------------------------------------------------------

    def create_access_token(
        self,
        *,
        client_id: str,
        user_id: str,
        scopes: list[str],
        cedar_permissions: dict[str, dict[str, bool]],
    ) -> AccessToken:
        token_str = token_urlsafe(48)
        now = _utc_now_iso()
        expires_at = (_utc_now() + timedelta(days=self.TOKEN_TTL_DAYS)).isoformat()
        token = AccessToken(
            token=token_str,
            client_id=client_id,
            user_id=user_id,
            scopes=sorted(set(scopes)),
            cedar_permissions=cedar_permissions,
            created_at=now,
            expires_at=expires_at,
        )
        with self._lock:
            self._tokens[token_str] = token
            self._save()
        return token

    def validate_token(self, token: str) -> AccessToken | None:
        with self._lock:
            t = self._tokens.get(token)
            if t is None or t.is_expired():
                return None
            return t

    def revoke_token(self, token: str) -> bool:
        with self._lock:
            if token not in self._tokens:
                return False
            del self._tokens[token]
            self._save()
            return True

    def revoke_client_tokens(self, *, client_id: str, user_id: str) -> int:
        with self._lock:
            to_remove = [
                k for k, v in self._tokens.items()
                if v.client_id == client_id and v.user_id == user_id
            ]
            for k in to_remove:
                del self._tokens[k]
            if to_remove:
                self._save()
            return len(to_remove)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _purge_expired_codes(self) -> None:
        expired = [k for k, v in self._codes.items() if v.is_expired()]
        for k in expired:
            del self._codes[k]

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        for item in raw.get("tokens") or []:
            if not isinstance(item, dict):
                continue
            t = AccessToken.from_dict(item)
            if t.token and not t.is_expired():
                self._tokens[t.token] = t

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": _utc_now_iso(),
            "tokens": [t.to_dict() for t in self._tokens.values() if not t.is_expired()],
        }
        self.path.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")
