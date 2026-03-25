from __future__ import annotations
import json, logging, os, urllib.request, urllib.error
from typing import Any

logger = logging.getLogger(__name__)

CREATEAI_API_URL = os.getenv("CREATEAI_API_URL", "https://api-main.aiml.asu.edu/query")
CREATEAI_PROJECT_ID = os.getenv("CREATEAI_PROJECT_ID", "65d38f803f46440cbd37f9d0b64c7a55")

# Model preference order — first that succeeds wins
_MODEL_CANDIDATES = [
    ("openai", "gpt4o"),
    ("aws", "claude3_5_sonnet"),
    ("openai", "gpt4o_mini"),
]

_MAX_SYSTEM_PROMPT_CHARS = 6000  # guard against huge context bloating the request


def get_token() -> str:
    t = os.getenv("CREATEAI_TOKEN", "").strip()
    if not t:
        raise RuntimeError("CREATEAI_TOKEN is not set")
    return t


def _do_request(payload: dict[str, Any], timeout: int) -> dict[str, Any]:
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


def chat_query(
    message: str,
    *,
    model_provider: str | None = None,
    model_name: str | None = None,
    history: list[dict[str, str]] | None = None,
    tools: list[dict[str, Any]] | None = None,
    system_prompt: str | None = None,
    session_id: str | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """POST to CreateAI /query, falling back through model candidates on 5xx errors."""

    # Truncate system prompt to avoid oversized payloads
    if system_prompt and len(system_prompt) > _MAX_SYSTEM_PROMPT_CHARS:
        system_prompt = system_prompt[:_MAX_SYSTEM_PROMPT_CHARS] + "\n\n[context truncated]"

    # Build candidate list — explicit override comes first
    candidates = list(_MODEL_CANDIDATES)
    if model_provider and model_name:
        candidates.insert(0, (model_provider, model_name))

    last_err: Exception = RuntimeError("No model candidates")
    for provider, name in candidates:
        payload: dict[str, Any] = {
            "action": "query",
            "request_source": "override_params",
            "query": message,
            "model_provider": provider,
            "model_name": name,
            "project_id": CREATEAI_PROJECT_ID,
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

        try:
            logger.debug("Trying CreateAI model %s/%s", provider, name)
            result = _do_request(payload, timeout)
            return result
        except RuntimeError as exc:
            last_err = exc
            err_str = str(exc)
            # Only retry on provider-side 5xx errors
            if "500" in err_str or "502" in err_str or "503" in err_str:
                logger.warning("Model %s/%s failed (%s), trying next candidate", provider, name, exc)
                continue
            raise  # non-5xx error — don't retry

    raise last_err
