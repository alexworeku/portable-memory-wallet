"""Base class shared by all LLM-backed agents."""
from __future__ import annotations

import json
import re
from typing import Any

from backend import createai_client


class AgentBase:
    """
    Thin wrapper around the CreateAI LLM client that provides:
    - A single _llm() call point
    - JSON extraction from free-form LLM responses
    - Graceful error propagation
    """

    DEFAULT_MODEL_PROVIDER = "aws"
    DEFAULT_MODEL_NAME = "claude3_5_sonnet"

    def __init__(
        self,
        model_provider: str = DEFAULT_MODEL_PROVIDER,
        model_name: str = DEFAULT_MODEL_NAME,
    ) -> None:
        self.model_provider = model_provider
        self.model_name = model_name

    # ── LLM call ────────────────────────────────────────────────────────────

    def _llm(
        self,
        prompt: str,
        *,
        system: str,
        timeout: int = 120,
    ) -> dict[str, Any]:
        return createai_client.chat_query(
            message=prompt,
            model_provider=self.model_provider,
            model_name=self.model_name,
            system_prompt=system,
            timeout=timeout,
        )

    # ── JSON extraction ──────────────────────────────────────────────────────

    def _extract_json(self, result: dict[str, Any]) -> Any:
        """
        Extract and parse JSON from an LLM response.
        Handles:
          - Raw JSON response
          - JSON wrapped in ```json ... ``` code blocks
          - JSON array/object embedded in prose
        """
        text = (
            result.get("response")
            or result.get("text")
            or result.get("answer")
            or result.get("message")
            or ""
        ).strip()

        # Direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # JSON inside a code block
        block = re.search(r"```(?:json)?\s*([\s\S]+?)```", text)
        if block:
            try:
                return json.loads(block.group(1).strip())
            except json.JSONDecodeError:
                pass

        # First JSON array or object found in prose
        for pattern in (r"(\[[\s\S]*\])", r"(\{[\s\S]*\})"):
            match = re.search(pattern, text)
            if match:
                try:
                    return json.loads(match.group(1))
                except json.JSONDecodeError:
                    pass

        return None
