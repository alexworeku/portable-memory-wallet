from __future__ import annotations
import json, os, urllib.request, urllib.error
from typing import Any

CREATEAI_API_URL = os.getenv("CREATEAI_API_URL", "https://api-main.aiml.asu.edu/query")
CREATEAI_PROJECT_ID = "65d38f803f46440cbd37f9d0b64c7a55"

def get_token() -> str:
    t = os.getenv("CREATEAI_TOKEN", "").strip()
    if not t:
        raise RuntimeError("CREATEAI_TOKEN is not set")
    return t

def chat_query(
    message: str,
    *,
    model_provider: str = "aws",
    model_name: str = "claude3_5_sonnet",
    history: list[dict[str, str]] | None = None,
    tools: list[dict[str, Any]] | None = None,
    system_prompt: str | None = None,
    session_id: str | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """POST to CreateAI /query and return the parsed JSON response."""
    payload: dict[str, Any] = {
        "action": "query",
        "request_source": "override_params",
        "query": message,
        "model_provider": model_provider,
        "model_name": model_name,
    }
    if session_id:
        payload["session_id"] = session_id
    model_params: dict[str, Any] = {}
    if system_prompt:
        model_params["system_prompt"] = system_prompt
    if history:
        model_params["history"] = history
        model_params["enable_history"] = True
    if tools:
        model_params["tools"] = tools
    if model_params:
        payload["model_params"] = model_params
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        CREATEAI_API_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {get_token()}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise RuntimeError(f"CreateAI API error {exc.code}: {body_text}") from exc
