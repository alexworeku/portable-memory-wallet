from __future__ import annotations

import argparse
import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.oauth_store import OAuthStore
from backend.runtime import build_wallet_service_from_env
from backend.utils import load_dotenv
from backend.wallet import PMWWalletError, PMWWalletService
from backend.routes import Router, RequestContext
from backend.routes.wallet import _register as register_wallet
from backend.routes.oauth import _register as register_oauth
from backend.routes.canvas import _register as register_canvas
from backend.routes.chat import _register as register_chat
from backend.routes.agents import _register as register_agents


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# Build the global router once at import time
_router = Router()
register_wallet(_router)
register_oauth(_router)
register_canvas(_router)
register_chat(_router)
register_agents(_router)


class PMWUIHandler(SimpleHTTPRequestHandler):
    wallet_service: PMWWalletService
    oauth_store: OAuthStore

    def __init__(self, *args: Any, directory: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, directory=directory, **kwargs)

    def _make_ctx(self, parsed) -> RequestContext:
        return RequestContext(
            _handler=self,
            path=parsed.path,
            raw_query=parsed.query or "",
            wallet_service=self.wallet_service,
            oauth_store=self.oauth_store,
        )

    def _dispatch(self, method: str) -> bool:
        parsed = urlparse(self.path)
        ctx = self._make_ctx(parsed)
        return _router.dispatch(method, parsed.path, ctx)

    # ── SPA / static pages ───────────────────────────────────────────────

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        # Static page aliases
        spa_aliases = {
            "/oauth/authorize": "/oauth_consent.html",
            "/connected-apps":  "/connected_apps.html",
            "/chat":            "/chat.html",
        }
        if path in spa_aliases:
            self.path = spa_aliases[path]
            super().do_GET()
            return

        # API routes
        if self._dispatch("GET"):
            return

        # Static fallback
        self.path = "/index.html" if path == "/" else path
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if not self._dispatch("POST"):
            self._send_json(404, {"error": "Not found"})

    def do_PUT(self) -> None:  # noqa: N802
        if not self._dispatch("PUT"):
            self._send_json(404, {"error": "Not found"})

    def do_PATCH(self) -> None:  # noqa: N802
        if not self._dispatch("PATCH"):
            self._send_json(404, {"error": "Not found"})

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._dispatch("DELETE"):
            self._send_json(404, {"error": "Not found"})

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    # ── Error override ───────────────────────────────────────────────────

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
            try:
                self._send_json(400, {"error": str(exc)})
            except Exception:
                pass
        except PermissionError as exc:
            try:
                self._send_json(403, {"error": str(exc)})
            except Exception:
                pass
        except Exception as exc:
            try:
                self._send_json(500, {"error": f"Internal server error: {exc}"})
            except Exception:
                pass

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt: str, *args: Any) -> None:
        pass  # suppress default access log


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="PMW UI Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args(argv)

    wallet_service, runtime = build_wallet_service_from_env()
    oauth_store_path = os.getenv("PMW_OAUTH_TOKEN_DB_PATH", "./oauth_tokens.json")
    oauth_store = OAuthStore(oauth_store_path)

    if not FRONTEND_DIR.exists():
        raise RuntimeError(f"PMW frontend directory not found: {FRONTEND_DIR}")

    handler = PMWUIHandler
    handler.wallet_service = wallet_service
    handler.oauth_store = oauth_store

    def factory(*a, **kw):
        return handler(*a, directory=str(FRONTEND_DIR), **kw)

    server = ThreadingHTTPServer((args.host, args.port), factory)
    print(f"PMW UI running at http://{args.host}:{args.port}")
    print(f"PMW PostgreSQL DSN: {runtime['postgres_dsn']}")
    print(f"Connected app grant DB: {runtime['grant_db_path']}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    main()
