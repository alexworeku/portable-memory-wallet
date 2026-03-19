from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import parse_qs


RouteHandler = Callable[["RequestContext"], None]


@dataclass
class Route:
    method: str
    pattern: str
    handler: RouteHandler
    _regex: re.Pattern = field(init=False, repr=False)

    def __post_init__(self) -> None:
        escaped   = re.escape(self.pattern)
        param_re  = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>[^/]+)", escaped)
        self._regex = re.compile(f"^{param_re}$")

    def match(self, path: str) -> dict[str, str] | None:
        m = self._regex.match(path)
        return m.groupdict() if m else None


class Router:
    def __init__(self) -> None:
        self._routes: list[Route] = []

    def add(self, method: str, pattern: str, handler: RouteHandler) -> None:
        self._routes.append(Route(method=method, pattern=pattern, handler=handler))

    def dispatch(self, method: str, path: str, ctx: "RequestContext") -> bool:
        for route in self._routes:
            if route.method.upper() != method.upper():
                continue
            params = route.match(path)
            if params is not None:
                ctx.path_params = params
                route.handler(ctx)
                return True
        return False


@dataclass
class RequestContext:
    """
    Passed to every route handler. Wraps the raw HTTP handler for response
    writing while exposing typed helpers and service references.
    """
    _handler: Any           # The PMWUIHandler instance (for wfile access)
    path: str
    raw_query: str
    # Core services
    memory_service: Any  = field(default=None)
    context_service: Any = field(default=None)
    grant_store: Any     = field(default=None)
    owner_user_id: str   = field(default="")
    # Legacy — kept so oauth.py continues to work
    wallet_service: Any  = field(default=None)
    oauth_store: Any     = field(default=None)
    # Path params populated by router
    path_params: dict[str, str] = field(default_factory=dict)
    _body: dict[str, Any] | None = field(default=None, init=False, repr=False)

    # ── query params ────────────────────────────────────────────

    @property
    def query(self) -> dict[str, list[str]]:
        return parse_qs(self.raw_query)

    def qget(self, key: str, default: str = "") -> str:
        """Return the first value for a query param, or default."""
        return (self.query.get(key) or [default])[0]

    # ── request body ────────────────────────────────────────────

    def read_body(self) -> dict[str, Any]:
        if self._body is None:
            length = int(self._handler.headers.get("Content-Length") or "0")
            if length <= 0:
                self._body = {}
            else:
                raw     = self._handler.rfile.read(length).decode("utf-8")
                decoded = json.loads(raw)
                self._body = decoded if isinstance(decoded, dict) else {}
        return self._body

    # ── response helpers ─────────────────────────────────────────

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self._handler.send_response(status)
        self._handler.send_header("Content-Type", "application/json; charset=utf-8")
        self._handler.send_header("Content-Length", str(len(body)))
        self._handler.end_headers()
        self._handler.wfile.write(body)

    def sse_start(self) -> None:
        """Send SSE response headers (call once before write_sse)."""
        self._handler.send_response(200)
        self._handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self._handler.send_header("Cache-Control", "no-cache")
        self._handler.send_header("X-Accel-Buffering", "no")
        self._handler.end_headers()

    def write_sse(self, event: str, data: Any) -> None:
        try:
            msg = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            self._handler.wfile.write(msg.encode("utf-8"))
            self._handler.wfile.flush()
        except Exception:
            pass

    def base_url(self) -> str:
        host   = self._handler.headers.get("Host") or "localhost:8090"
        scheme = "https" if self._handler.headers.get("X-Forwarded-Proto") == "https" else "http"
        return f"{scheme}://{host}"
