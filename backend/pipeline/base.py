"""Base class shared by all LLM-backed pipeline processors."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from backend import createai_client

logger = logging.getLogger(__name__)


class LLMBase:
    """
    Thin wrapper around the CreateAI LLM client that provides:
    - A single _llm() call point with text-string return
    - JSON extraction from free-form LLM responses
    - Graceful error propagation
    """

    DEFAULT_MODEL_PROVIDER = "aws"
    DEFAULT_MODEL_NAME = "claude3_5_sonnet"

    def __init__(
        self,
        learner_id: str,
        model_provider: str = DEFAULT_MODEL_PROVIDER,
        model_name: str = DEFAULT_MODEL_NAME,
    ) -> None:
        self.learner_id = learner_id
        self.model_provider = model_provider
        self.model_name = model_name

    # ── LLM call ────────────────────────────────────────────────────────────

    def _llm(
        self,
        message: str,
        *,
        system: str | None = None,
        history: list | None = None,
        tools: list | None = None,
    ) -> str:
        """
        Call the LLM and return the response text as a plain string.
        Returns "" on any error.
        """
        try:
            result = createai_client.chat_query(
                message=message,
                model_provider=self.model_provider,
                model_name=self.model_name,
                system_prompt=system,
                history=history,
                tools=tools,
            )
            return (
                result.get("response")
                or result.get("text")
                or result.get("answer")
                or result.get("message")
                or ""
            ).strip()
        except Exception as exc:
            logger.error("LLMBase._llm failed: %s", exc)
            return ""

    # ── JSON extraction ──────────────────────────────────────────────────────

    def _extract_json(self, text: str) -> Any:
        """
        Extract and parse JSON from an LLM response string.
        Handles:
          - Raw JSON string
          - JSON wrapped in ```json ... ``` code blocks
          - JSON array/object embedded in prose

        Returns None on complete failure.
        """
        if not text:
            return None

        text = text.strip()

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
