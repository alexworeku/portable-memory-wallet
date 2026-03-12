from __future__ import annotations

import argparse
import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlparse

from backend.oauth_store import OAuthStore
from backend.runtime import build_wallet_service_from_env
from backend.wallet import PMWWalletError, PMWWalletService


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class PMWUIHandler(SimpleHTTPRequestHandler):
    wallet_service: PMWWalletService
    oauth_store: OAuthStore

    def __init__(self, *args: Any, directory: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, directory=directory, **kwargs)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/.well-known/oauth-authorization-server":
            base = self._base_url()
            self._send_json(200, {
                "issuer": base,
                "authorization_endpoint": f"{base}/oauth/authorize",
                "token_endpoint": f"{base}/oauth/token",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code"],
                "code_challenge_methods_supported": ["S256"],
                "scopes_supported": [
                    "mcp:memory:read",
                    "mcp:memory:write",
                ],
                "token_endpoint_auth_methods_supported": ["none"],
            })
            return

        if path == "/oauth/authorize":
            # Serve the consent page as a static file
            self.path = "/oauth_consent.html"
            super().do_GET()
            return

        if path == "/connected-apps":
            self.path = "/connected_apps.html"
            super().do_GET()
            return

        if path == "/api/health":
            self._send_json(200, {"status": "ok", "service": "pmw_wallet"})
            return
        if path == "/api/wallet/overview":
            buckets = self.wallet_service.list_buckets()
            total_objects = sum(int(item.get("item_count") or 0) for item in buckets)
            latest = self.wallet_service.list_latest_memory(limit=12)
            self._send_json(
                200,
                {
                    "buckets": buckets,
                    "total_objects": total_objects,
                    "connected_apps": len(self.wallet_service.connected_apps()),
                    "latest_memory": latest,
                },
            )
            return
        if path == "/api/wallet/latest":
            params = parse_qs(parsed.query)
            bucket = (params.get("bucket") or [""])[0].strip() or None
            limit = int((params.get("limit") or ["20"])[0])
            latest = self.wallet_service.list_latest_memory(bucket=bucket, limit=limit)
            self._send_json(200, {"count": len(latest), "items": latest})
            return
        if path.startswith("/api/wallet/buckets/") and path.endswith("/objects"):
            bucket = unquote(path[len("/api/wallet/buckets/") : -len("/objects")]).strip("/")
            prefix = (parse_qs(parsed.query).get("prefix") or [None])[0]
            objects = self.wallet_service.list_objects(bucket=bucket, prefix=prefix)
            self._send_json(200, {"bucket": bucket, "count": len(objects), "objects": objects})
            return
        if path == "/api/wallet/object":
            params = parse_qs(parsed.query)
            bucket = (params.get("bucket") or [""])[0]
            key = (params.get("key") or [""])[0]
            if not bucket or not key:
                self._send_json(400, {"error": "bucket and key are required"})
                return
            obj = self.wallet_service.get_object(bucket=bucket, key=key)
            self._send_json(200, {"object": obj})
            return
        if path == "/api/wallet/apps":
            apps = self.wallet_service.connected_apps()
            self._send_json(200, {"apps": apps})
            return
        if path.startswith("/api/wallet/apps/"):
            suffix = unquote(path.split("/api/wallet/apps/", 1)[1]).strip("/")
            if not suffix:
                self._send_json(400, {"error": "app id is required"})
                return
            if suffix.endswith("/memories"):
                app_id = suffix[: -len("/memories")].strip("/")
                params = parse_qs(parsed.query)
                limit = int((params.get("limit") or ["40"])[0])
                query = (params.get("query") or [""])[0].strip() or None
                items = self.wallet_service.app_memories(app_id=app_id, limit=limit, query=query)
                self._send_json(200, {"app_id": app_id, "count": len(items), "items": items})
                return
            app_id = suffix
            app = self.wallet_service.connected_app(app_id=app_id)
            if app is None:
                self._send_json(404, {"error": "app not found"})
                return
            self._send_json(200, {"app": app})
            return

        self.path = "/index.html" if path == "/" else path
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/oauth/authorize":
            payload = self._read_json_body()
            client_id     = str(payload.get("client_id") or "").strip()
            redirect_uri  = str(payload.get("redirect_uri") or "").strip()
            code_challenge= str(payload.get("code_challenge") or "").strip()
            scopes        = [str(s) for s in payload.get("scopes") or []]
            cedar_perms   = payload.get("cedar_permissions")
            state         = str(payload.get("state") or "").strip()
            if not client_id or not redirect_uri or not code_challenge:
                self._send_json(400, {"error": "client_id, redirect_uri, and code_challenge are required"})
                return
            if not isinstance(cedar_perms, dict):
                self._send_json(400, {"error": "cedar_permissions must be an object"})
                return
            code = self.oauth_store.create_auth_code(
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                scopes=scopes,
                cedar_permissions=cedar_perms,
            )
            qs = {"code": code}
            if state:
                qs["state"] = state
            redirect_to = redirect_uri + ("&" if "?" in redirect_uri else "?") + urlencode(qs)
            self._send_json(200, {"redirect_to": redirect_to})
            return

        if path == "/oauth/token":
            payload = self._read_json_body()
            grant_type    = str(payload.get("grant_type") or "")
            code          = str(payload.get("code") or "").strip()
            client_id     = str(payload.get("client_id") or "").strip()
            redirect_uri  = str(payload.get("redirect_uri") or "").strip()
            code_verifier = str(payload.get("code_verifier") or "").strip()
            if grant_type != "authorization_code":
                self._send_json(400, {"error": "unsupported_grant_type"})
                return
            if not code or not client_id or not redirect_uri or not code_verifier:
                self._send_json(400, {"error": "code, client_id, redirect_uri, and code_verifier are required"})
                return
            auth_code = self.oauth_store.exchange_code(
                code=code,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_verifier=code_verifier,
            )
            if auth_code is None:
                self._send_json(400, {"error": "invalid_grant"})
                return
            user_id = self.wallet_service.owner_user_id
            access_token = self.oauth_store.create_access_token(
                client_id=client_id,
                user_id=user_id,
                scopes=auth_code.scopes,
                cedar_permissions=auth_code.cedar_permissions,
            )
            # Persist as a connected app grant
            self.wallet_service.grant_store.upsert(
                user_id=user_id,
                client_id=client_id,
                scopes=auth_code.scopes,
            )
            self.wallet_service.grant_store.update_management(
                user_id=user_id,
                client_id=client_id,
                cedar_permissions=auth_code.cedar_permissions,
            )
            self._send_json(200, {
                "access_token": access_token.token,
                "token_type": "Bearer",
                "expires_in": OAuthStore.TOKEN_TTL_DAYS * 86400,
                "scope": " ".join(access_token.scopes),
            })
            return

        if path == "/api/wallet/object":
            payload = self._read_json_body()
            bucket = str(payload.get("bucket") or "").strip()
            text = str(payload.get("text") or "").strip()
            key = str(payload.get("key") or "").strip() or None
            title = str(payload.get("title") or "").strip() or None
            tags = payload.get("tags") if isinstance(payload.get("tags"), list) else []
            attributes = payload.get("attributes") if isinstance(payload.get("attributes"), dict) else {}
            obj = self.wallet_service.put_text_object(
                bucket=bucket,
                key=key,
                text=text,
                title=title,
                tags=[str(item) for item in tags],
                attributes=attributes,
            )
            self._send_json(200, {"object": obj, "status": "saved"})
            return
        if path == "/api/wallet/buckets":
            payload = self._read_json_body()
            name = str(payload.get("name") or "").strip()
            description = str(payload.get("description") or "").strip()
            slug = str(payload.get("slug") or "").strip() or None
            bucket = self.wallet_service.create_bucket(name=name, description=description, slug=slug)
            self._send_json(200, {"bucket": bucket, "status": "created"})
            return
        if path == "/api/wallet/context":
            payload = self._read_json_body()
            query = str(payload.get("query") or "").strip()
            if not query:
                self._send_json(400, {"error": "query is required"})
                return
            limit = min(int(payload.get("limit") or 8), 20)
            result = self.wallet_service.fetch_context(query=query, limit=limit)
            self._send_json(200, result)
            return
        if path == "/api/wallet/search":
            payload = self._read_json_body()
            query = str(payload.get("query") or "").strip()
            buckets = payload.get("buckets") if isinstance(payload.get("buckets"), list) else None
            limit = int(payload.get("limit") or 10)
            result = self.wallet_service.semantic_search(
                query=query,
                buckets=[str(item) for item in buckets] if buckets else None,
                limit=limit,
            )
            self._send_json(200, result)
            return
        if path == "/api/wallet/nl":
            payload = self._read_json_body()
            command = str(payload.get("command") or "").strip()
            result = self.wallet_service.execute_nl_command(command=command)
            self._send_json(200, result)
            return

        self._send_json(404, {"error": "Not found"})

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/wallet/object":
            self._send_json(404, {"error": "Not found"})
            return
        payload = self._read_json_body()
        bucket = str(payload.get("bucket") or "").strip()
        key = str(payload.get("key") or "").strip()
        text = str(payload.get("text") or "").strip()
        title = str(payload.get("title") or "").strip() or None
        tags = payload.get("tags") if isinstance(payload.get("tags"), list) else []
        attributes = payload.get("attributes") if isinstance(payload.get("attributes"), dict) else {}
        if not key:
            self._send_json(400, {"error": "key is required for updates"})
            return
        obj = self.wallet_service.put_text_object(
            bucket=bucket,
            key=key,
            text=text,
            title=title,
            tags=[str(item) for item in tags],
            attributes=attributes,
        )
        self._send_json(200, {"object": obj, "status": "updated"})

    def do_PATCH(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/wallet/apps/"):
            self._send_json(404, {"error": "Not found"})
            return
        app_id = unquote(path.split("/api/wallet/apps/", 1)[1]).strip()
        payload = self._read_json_body()
        access = payload.get("access")
        if access is not None and not isinstance(access, dict):
            self._send_json(400, {"error": "access must be an object"})
            return
        cedar_permissions = payload.get("cedar_permissions")
        if cedar_permissions is not None and not isinstance(cedar_permissions, dict):
            self._send_json(400, {"error": "cedar_permissions must be an object"})
            return
        enabled = payload.get("enabled")
        if enabled is not None:
            enabled = bool(enabled)
        duration_days = payload.get("access_duration_days")
        if duration_days is not None:
            duration_days = int(duration_days)
        access_expires_at = payload.get("access_expires_at")
        updated = self.wallet_service.update_app_access(
            app_id=app_id,
            access=access if isinstance(access, dict) else None,
            enabled=enabled,
            cedar_permissions=cedar_permissions if isinstance(cedar_permissions, dict) else None,
            access_duration_days=duration_days,
            access_expires_at=str(access_expires_at).strip() if access_expires_at is not None else None,
        )
        if not updated:
            self._send_json(404, {"error": "app not found"})
            return
        self._send_json(200, {"app": updated})

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/wallet/object":
            params = parse_qs(parsed.query)
            bucket = (params.get("bucket") or [""])[0]
            key = (params.get("key") or [""])[0]
            if not bucket or not key:
                self._send_json(400, {"error": "bucket and key are required"})
                return
            deleted = self.wallet_service.delete_object(bucket=bucket, key=key)
            self._send_json(200, {"deleted": deleted, "bucket": bucket, "key": key})
            return

        if path.startswith("/api/wallet/apps/"):
            app_id = unquote(path.split("/api/wallet/apps/", 1)[1]).strip()
            revoked = self.wallet_service.revoke_app(app_id=app_id)
            self._send_json(200, {"revoked": revoked, "app_id": app_id})
            return
        if path.startswith("/api/wallet/buckets/"):
            bucket = unquote(path.split("/api/wallet/buckets/", 1)[1]).strip("/")
            payload = self._read_json_body()
            confirmation_text = str(payload.get("confirm_text") or "").strip()
            deleted = self.wallet_service.delete_bucket(bucket=bucket, confirmation_text=confirmation_text)
            self._send_json(200, {"deleted": deleted, "bucket": bucket})
            return

        self._send_json(404, {"error": "Not found"})

    def _base_url(self) -> str:
        host = self.headers.get("Host") or "localhost:8090"
        scheme = "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"
        return f"{scheme}://{host}"

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        decoded = json.loads(raw)
        if not isinstance(decoded, dict):
            raise PMWWalletError("Request body must be a JSON object.")
        return decoded

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        if self.path.startswith("/api/"):
            self._send_json(code, {"error": message or "request error"})
            return
        super().send_error(code, message, explain)

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except PMWWalletError as exc:
            self._send_json(400, {"error": str(exc)})
        except PermissionError as exc:
            self._send_json(403, {"error": str(exc)})
        except FileNotFoundError as exc:
            self._send_json(404, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive
            self._send_json(500, {"error": f"Server error: {exc}"})

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def run_server(host: str, port: int) -> None:
    if not FRONTEND_DIR.exists():
        raise RuntimeError(f"PMW frontend directory not found: {FRONTEND_DIR}")
    wallet_service, runtime = build_wallet_service_from_env()
    oauth_store_path = os.getenv("PMW_OAUTH_TOKEN_DB_PATH", "./oauth_tokens.json")
    oauth_store = OAuthStore(oauth_store_path)

    class BoundHandler(PMWUIHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(FRONTEND_DIR), **kwargs)

    BoundHandler.wallet_service = wallet_service
    BoundHandler.oauth_store = oauth_store

    httpd = ThreadingHTTPServer((host, port), BoundHandler)
    print(f"PMW UI running at http://{host}:{port}")
    print(f"PMW PostgreSQL DSN: {runtime['postgres_dsn']}")
    print(f"Connected app grant DB: {runtime['grant_db_path']}")
    print("Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve PMW (Portable Memory Wallet) UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args(argv)
    run_server(args.host, args.port)
    return 0
