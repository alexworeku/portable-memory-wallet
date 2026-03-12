"""
MCP tool tests — run without any server process.

Tests three things:
  1. OAuth store  — code creation, PKCE exchange, token issue/validate
  2. Authorization — scope checks, Cedar per-bucket permission enforcement
  3. Tool logic   — each of the 10 MCP tools with a realistic token

Usage:
    python -m pytest tests/test_mcp_tools.py -v
    # or run directly:
    python tests/test_mcp_tools.py
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import sys
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any

# Ensure project root is on sys.path when run directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ---------------------------------------------------------------------------
# Minimal test harness (no pytest dependency required)
# ---------------------------------------------------------------------------

_results: list[tuple[str, bool, str]] = []


def test(name: str):
    """Decorator that registers a test function."""
    def decorator(fn):
        _results.append((name, fn))
        return fn
    return decorator


@contextmanager
def raises(exc_type: type):
    """Assert that the block raises exc_type."""
    try:
        yield
        raise AssertionError(f"Expected {exc_type.__name__} but nothing was raised")
    except exc_type:
        pass


def run_all() -> bool:
    passed = failed = 0
    for name, fn in _results:
        try:
            fn()
            print(f"  ✓  {name}")
            passed += 1
        except Exception:
            print(f"  ✗  {name}")
            traceback.print_exc()
            failed += 1
    print(f"\n{passed} passed, {failed} failed")
    return failed == 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _pkce_pair() -> tuple[str, str]:
    """Returns (verifier, challenge)."""
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _make_token(
    client_id: str = "test-tutor-app",
    scopes: list[str] | None = None,
    cedar: dict[str, dict[str, bool]] | None = None,
):
    """Create an AccessToken fixture without hitting the DB."""
    from backend.oauth_store import AccessToken
    from datetime import datetime, timedelta, timezone
    expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    return AccessToken(
        token=secrets.token_urlsafe(32),
        client_id=client_id,
        user_id="demo.learner",
        scopes=scopes or ["mcp:memory:read", "mcp:memory:write"],
        cedar_permissions=cedar or {
            "profile":        {"ListBucket": True,  "GetObject": True,  "PutObject": True,  "DeleteObject": False},
            "goals":          {"ListBucket": True,  "GetObject": True,  "PutObject": True,  "DeleteObject": False},
            "progress":       {"ListBucket": True,  "GetObject": True,  "PutObject": True,  "DeleteObject": False},
            "performance":    {"ListBucket": True,  "GetObject": True,  "PutObject": False, "DeleteObject": False},
            "knowledge_gaps": {"ListBucket": True,  "GetObject": True,  "PutObject": True,  "DeleteObject": True},
            "mastery":        {"ListBucket": True,  "GetObject": True,  "PutObject": True,  "DeleteObject": True},
            "preferences":    {"ListBucket": True,  "GetObject": True,  "PutObject": True,  "DeleteObject": False},
            "schedule":       {"ListBucket": True,  "GetObject": True,  "PutObject": True,  "DeleteObject": False},
        },
        created_at=datetime.now(timezone.utc).isoformat(),
        expires_at=expires,
    )


def _inject_token(token):
    """Set _current_token context var as the middleware would."""
    from backend.mcp_server import _current_token
    return _current_token.set(token)


def _reset_token(token_var, tok):
    from backend.mcp_server import _current_token
    _current_token.reset(tok)


# ---------------------------------------------------------------------------
# 1 · OAuth store
# ---------------------------------------------------------------------------

@test("OAuth: create auth code and exchange with valid PKCE")
def _():
    import tempfile, os
    from backend.oauth_store import OAuthStore
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        path = f.name
    try:
        store = OAuthStore(path)
        verifier, challenge = _pkce_pair()
        code = store.create_auth_code(
            client_id="app1",
            redirect_uri="http://localhost/cb",
            code_challenge=challenge,
            scopes=["mcp:memory:read"],
            cedar_permissions={"goals": {"GetObject": True}},
        )
        assert code
        auth_code = store.exchange_code(
            code=code,
            client_id="app1",
            redirect_uri="http://localhost/cb",
            code_verifier=verifier,
        )
        assert auth_code is not None
        assert auth_code.client_id == "app1"
        assert "mcp:memory:read" in auth_code.scopes
        # Code is consumed — second exchange must fail
        assert store.exchange_code(
            code=code, client_id="app1",
            redirect_uri="http://localhost/cb", code_verifier=verifier,
        ) is None
    finally:
        os.unlink(path)


@test("OAuth: PKCE rejects wrong verifier")
def _():
    import tempfile, os
    from backend.oauth_store import OAuthStore
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        path = f.name
    try:
        store = OAuthStore(path)
        _, challenge = _pkce_pair()
        code = store.create_auth_code(
            client_id="app1", redirect_uri="http://localhost/cb",
            code_challenge=challenge, scopes=[], cedar_permissions={},
        )
        result = store.exchange_code(
            code=code, client_id="app1",
            redirect_uri="http://localhost/cb",
            code_verifier="wrong-verifier",
        )
        assert result is None
    finally:
        os.unlink(path)


@test("OAuth: issue access token, validate, revoke")
def _():
    import tempfile, os
    from backend.oauth_store import OAuthStore
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        path = f.name
    try:
        store = OAuthStore(path)
        token = store.create_access_token(
            client_id="app1", user_id="u1",
            scopes=["mcp:memory:read"],
            cedar_permissions={"goals": {"GetObject": True}},
        )
        assert store.validate_token(token.token) is not None
        store.revoke_token(token.token)
        assert store.validate_token(token.token) is None
    finally:
        os.unlink(path)


# ---------------------------------------------------------------------------
# 2 · Authorization checks
# ---------------------------------------------------------------------------

@test("Auth: missing read scope blocks read tools")
def _():
    from backend.mcp_server import fetch_learner_context, _current_token
    token = _make_token(scopes=["mcp:memory:write"])  # no read scope
    tok = _inject_token(token)
    try:
        with raises(PermissionError):
            fetch_learner_context(query="test")
    finally:
        _reset_token(_current_token, tok)


@test("Auth: missing write scope blocks write tools")
def _():
    from backend.mcp_server import save_learner_memory, _current_token
    token = _make_token(scopes=["mcp:memory:read"])  # no write scope
    tok = _inject_token(token)
    try:
        with raises(PermissionError):
            save_learner_memory(bucket="goals", text="some goal")
    finally:
        _reset_token(_current_token, tok)


@test("Auth: Cedar blocks PutObject on bucket where write=False")
def _():
    from backend.mcp_server import save_learner_memory, _current_token
    cedar = {
        "performance": {"ListBucket": True, "GetObject": True, "PutObject": False, "DeleteObject": False},
    }
    token = _make_token(scopes=["mcp:memory:read", "mcp:memory:write"], cedar=cedar)
    tok = _inject_token(token)
    try:
        with raises(PermissionError):
            save_learner_memory(bucket="performance", text="score 80%")
    finally:
        _reset_token(_current_token, tok)


@test("Auth: Cedar blocks DeleteObject on bucket where delete=False")
def _():
    from backend.mcp_server import delete_learner_memory, _current_token
    cedar = {
        "goals": {"ListBucket": True, "GetObject": True, "PutObject": True, "DeleteObject": False},
    }
    token = _make_token(scopes=["mcp:memory:read", "mcp:memory:write"], cedar=cedar)
    tok = _inject_token(token)
    try:
        with raises(PermissionError):
            delete_learner_memory(bucket="goals", key="some-key.json")
    finally:
        _reset_token(_current_token, tok)


@test("Auth: no token raises PermissionError")
def _():
    from backend.mcp_server import list_memory_buckets, _current_token
    tok = _current_token.set(None)
    try:
        with raises(PermissionError):
            list_memory_buckets()
    finally:
        _current_token.reset(tok)


# ---------------------------------------------------------------------------
# 3 · Tool logic (requires live PostgreSQL — skipped if DB unavailable)
# ---------------------------------------------------------------------------

def _wallet_available() -> bool:
    try:
        from backend.runtime import build_wallet_service_from_env
        w, _ = build_wallet_service_from_env()
        w.list_buckets()
        return True
    except Exception:
        return False


SKIP_DB = not _wallet_available()


def db_test(name: str):
    """Like @test but skips if DB is unavailable."""
    def decorator(fn):
        def wrapped():
            if SKIP_DB:
                print(f"     (skipped — DB not available)")
                return
            fn()
        _results.append((name, wrapped))
        return wrapped
    return decorator


@db_test("Tools: list_memory_buckets returns 8 buckets")
def _():
    from backend.mcp_server import list_memory_buckets, _current_token
    token = _make_token()
    tok = _inject_token(token)
    try:
        buckets = list_memory_buckets()
        assert len(buckets) == 8, f"Expected 8 buckets, got {len(buckets)}"
        slugs = {b["memory_type"] for b in buckets}
        assert slugs == {"profile","goals","progress","performance","knowledge_gaps","mastery","preferences","schedule"}
    finally:
        _reset_token(_current_token, tok)


@db_test("Tools: save then retrieve from knowledge_gaps")
def _():
    from backend.mcp_server import save_learner_memory, get_bucket_memories, delete_learner_memory, _current_token
    token = _make_token()
    tok = _inject_token(token)
    key = None
    try:
        saved = save_learner_memory(
            bucket="knowledge_gaps",
            text="Struggles with integration by parts in calculus",
            title="Calc gap: integration by parts",
            tags=["calculus", "integration"],
        )
        assert saved["memory_type"] == "knowledge_gaps"
        assert "integration by parts" in saved["plain_text"]
        key = saved["key"]

        items = get_bucket_memories(bucket="knowledge_gaps", limit=5)
        assert items["count"] >= 1
        found = any(i["key"] == key for i in items["items"])
        assert found, "Saved item not found in bucket"
    finally:
        if key:
            delete_learner_memory(bucket="knowledge_gaps", key=key)
        _reset_token(_current_token, tok)


@db_test("Tools: bulk_save_memories — partial success with mixed permissions")
def _():
    from backend.mcp_server import bulk_save_memories, delete_learner_memory, _current_token
    # performance has PutObject=False in default fixture
    token = _make_token()
    tok = _inject_token(token)
    saved_keys: list[tuple[str, str]] = []
    try:
        result = bulk_save_memories([
            {"bucket": "mastery",     "text": "Understands derivatives",    "title": "Derivatives OK"},
            {"bucket": "performance", "text": "Scored 90% on midterm"},      # blocked — no PutObject
            {"bucket": "goals",       "text": "Finish calc module by March", "title": "Calc goal"},
        ])
        assert result["saved_count"] == 2, f"Expected 2 saved, got {result['saved_count']}"
        assert result["error_count"] == 1, f"Expected 1 error, got {result['error_count']}"
        assert result["errors"][0]["bucket"] == "performance"
        for item in result["saved"]:
            saved_keys.append((item["memory_type"], item["key"]))
    finally:
        for bucket, key in saved_keys:
            try:
                delete_learner_memory(bucket=bucket, key=key)
            except Exception:
                pass
        _reset_token(_current_token, tok)


@db_test("Tools: fetch_learner_context returns snapshot + relevant memories")
def _():
    from backend.mcp_server import save_learner_memory, fetch_learner_context, delete_learner_memory, _current_token
    token = _make_token()
    tok = _inject_token(token)
    saved_keys: list[tuple[str, str]] = []
    try:
        for bucket, text in [
            ("knowledge_gaps", "Cannot solve quadratic equations"),
            ("goals",          "Master algebra by end of semester"),
            ("mastery",        "Fully understands linear equations"),
        ]:
            item = save_learner_memory(bucket=bucket, text=text)
            saved_keys.append((bucket, item["key"]))

        ctx = fetch_learner_context(query="student struggling with algebra equations", limit=5)
        assert "snapshot" in ctx
        assert "relevant_memories" in ctx
        assert isinstance(ctx["relevant_memories"], list)
    finally:
        for bucket, key in saved_keys:
            try:
                delete_learner_memory(bucket=bucket, key=key)
            except Exception:
                pass
        _reset_token(_current_token, tok)


@db_test("Tools: get_learner_snapshot returns all accessible buckets")
def _():
    from backend.mcp_server import get_learner_snapshot, _current_token
    token = _make_token()
    tok = _inject_token(token)
    try:
        snap = get_learner_snapshot()
        assert "snapshot" in snap
        assert "accessible_buckets" in snap
        assert snap["total_buckets"] == 8
    finally:
        _reset_token(_current_token, tok)


@db_test("Tools: search_learner_memory returns scored results")
def _():
    from backend.mcp_server import save_learner_memory, search_learner_memory, delete_learner_memory, _current_token
    token = _make_token()
    tok = _inject_token(token)
    key = None
    try:
        item = save_learner_memory(bucket="knowledge_gaps", text="Struggles with matrix multiplication")
        key = item["key"]

        result = search_learner_memory(query="matrix operations", limit=5)
        assert "results" in result
        assert isinstance(result["results"], list)
    finally:
        if key:
            delete_learner_memory(bucket="knowledge_gaps", key=key)
        _reset_token(_current_token, tok)


@db_test("Tools: list_connected_apps is accessible with read scope")
def _():
    from backend.mcp_server import list_connected_apps, _current_token
    token = _make_token(scopes=["mcp:memory:read"])
    tok = _inject_token(token)
    try:
        apps = list_connected_apps()
        assert isinstance(apps, list)
    finally:
        _reset_token(_current_token, tok)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("\n── OAuth store ──────────────────────────────")
    print("── Authorization enforcement ────────────────")
    print("── Tool logic (DB required) ─────────────────\n")
    ok = run_all()
    sys.exit(0 if ok else 1)
