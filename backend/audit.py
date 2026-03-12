from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.utils import compact_json, utc_now_iso


class AuditLogger:
    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def log(
        self,
        *,
        action: str,
        learner_id: str,
        role: str | None,
        purpose: str | None,
        keys: list[str],
        extra: dict[str, Any] | None = None,
    ) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "ts": utc_now_iso(),
            "action": action,
            "learner_id": learner_id,
            "role": role,
            "purpose": purpose,
            "keys": keys,
        }
        if extra:
            payload.update(extra)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(compact_json(payload))
            handle.write("\n")
