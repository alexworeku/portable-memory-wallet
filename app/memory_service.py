from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from app.schema import LearnerContextSnapshot, LearnerEvent
from app.utils import compact_json


class MemoryServiceError(RuntimeError):
    """Raised when the memory service cannot complete an operation."""


@dataclass(slots=True)
class OpenMemoryMemoryService:
    api_url: str | None
    api_key: str | None = None
    app_name: str = "learner-link-memory-protocol"
    _client: Any | None = field(init=False, default=None, repr=False)

    def memory_get_snapshot(self, learner_id: str) -> LearnerContextSnapshot | None:
        records = self._list_records(learner_id)
        snapshots = [record for record in records if self._record_type(record) == "snapshot"]
        if not snapshots:
            return None
        snapshots.sort(key=lambda item: item.get("metadata_", {}).get("updated_at", ""), reverse=True)
        for record in snapshots:
            payload = self._try_decode_payload(record)
            if payload:
                return LearnerContextSnapshot.model_validate(payload)
        return None

    def memory_put_snapshot(self, snapshot: LearnerContextSnapshot) -> bool:
        records = self._list_records(snapshot.learner_id)
        existing_snapshot_ids = [record["id"] for record in records if self._record_type(record) == "snapshot"]
        self._create_record(
            snapshot.learner_id,
            snapshot.model_dump(mode="json"),
            metadata={
                "record_type": "snapshot",
                "schema_version": snapshot.schema_version,
                "updated_at": snapshot.updated_at,
            },
        )
        if existing_snapshot_ids:
            self._delete_records(snapshot.learner_id, existing_snapshot_ids)
        return True

    def memory_append_event(self, event: LearnerEvent) -> bool:
        self._create_record(
            event.learner_id,
            event.model_dump(mode="json"),
            metadata={
                "record_type": "event",
                "schema_version": event.schema_version,
                "event_id": event.event_id,
                "timestamp": event.timestamp,
            },
        )
        return True

    def memory_list_events(self, learner_id: str, limit: int = 50) -> list[LearnerEvent]:
        records = self._list_records(learner_id)
        events = [record for record in records if self._record_type(record) == "event"]
        events.sort(key=lambda item: item.get("metadata_", {}).get("timestamp", ""), reverse=True)
        parsed: list[LearnerEvent] = []
        for record in events:
            payload = self._try_decode_payload(record)
            if payload:
                parsed.append(LearnerEvent.model_validate(payload))
            if len(parsed) >= limit:
                break
        return parsed

    def memory_clear(self, learner_id: str) -> bool:
        records = self._list_records(learner_id)
        ids = [record["id"] for record in records]
        if ids:
            self._delete_records(learner_id, ids)
        return True

    def close(self) -> None:
        return

    def _get_client(self) -> Any:
        if not self.api_url:
            raise MemoryServiceError("OPENMEMORY_API_URL is required")
        return self.api_url.rstrip("/")

    def _list_records(self, learner_id: str) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        page = 1
        while True:
            response = self._request_json(
                "GET",
                "/api/v1/memories/",
                params={"user_id": learner_id, "page": page, "page_size": 100},
                allow_statuses={404, 500},
            )
            status_code = response["status"]
            if status_code == 404:
                detail = self._error_detail(response)
                if detail == "User not found":
                    return []
                raise MemoryServiceError(detail)
            if status_code >= 500:
                return self._list_records_by_app()
            payload = response["json"]
            items = payload.get("items") or payload.get("results") or []
            if not isinstance(items, list):
                return self._list_records_by_app()
            records.extend(items)
            total_pages = payload.get("pages")
            if not items or (isinstance(total_pages, int) and page >= total_pages):
                break
            page += 1
        return records

    def _list_records_by_app(self) -> list[dict[str, Any]]:
        app_id = self._get_app_id()
        if not app_id:
            return []
        page = 1
        records: list[dict[str, Any]] = []
        while True:
            response = self._request_json(
                "GET",
                f"/api/v1/apps/{app_id}/memories",
                params={"page": page, "page_size": 100},
            )
            payload = response["json"]
            items = payload.get("memories") or []
            if not isinstance(items, list):
                break
            records.extend(items)
            total = int(payload.get("total", len(records)))
            page_size = int(payload.get("page_size", 100))
            if not items or len(records) >= total or len(items) < page_size:
                break
            page += 1
        return records

    def _get_app_id(self) -> str | None:
        response = self._request_json(
            "GET",
            "/api/v1/apps/",
            params={"name": self.app_name, "page": 1, "page_size": 100},
        )
        payload = response["json"]
        apps = payload.get("apps") or []
        if not isinstance(apps, list):
            return None
        for app in apps:
            if app.get("name") == self.app_name:
                app_id = app.get("id")
                if isinstance(app_id, str):
                    return app_id
        return None

    def _create_record(self, learner_id: str, payload: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
        metadata_payload = dict(metadata)
        metadata_payload["payload"] = payload
        text_summary = self._build_text_summary(learner_id, payload, metadata)
        response = self._request_json(
            "POST",
            "/api/v1/memories/",
            json_body={
                "user_id": learner_id,
                "text": text_summary,
                "metadata": metadata_payload,
                "infer": False,
                "app": self.app_name,
            },
            allow_statuses={404},
        )
        if response["status"] == 404:
            detail = self._error_detail(response)
            if detail == "User not found":
                raise MemoryServiceError(
                    f'OpenMemory user "{learner_id}" does not exist. Start the local stack with USER={learner_id} '
                    "or set LEARNER_ID to the USER value used when OpenMemory started."
                )
            raise MemoryServiceError(detail)
        payload = response["json"]
        if isinstance(payload, dict) and payload.get("error"):
            raise MemoryServiceError(str(payload["error"]))
        return payload

    def _delete_records(self, learner_id: str, memory_ids: list[str]) -> None:
        response = self._request_json(
            "DELETE",
            "/api/v1/memories/",
            json_body={"memory_ids": memory_ids, "user_id": learner_id},
            allow_statuses={404},
        )
        if response["status"] == 404:
            detail = self._error_detail(response)
            if detail == "User not found":
                return
            raise MemoryServiceError(detail)

    @staticmethod
    def _record_type(record: dict[str, Any]) -> str | None:
        metadata = record.get("metadata_") or {}
        if isinstance(metadata, dict):
            return metadata.get("record_type")
        return None

    @staticmethod
    def _decode_payload(record: dict[str, Any]) -> dict[str, Any]:
        metadata = record.get("metadata_") or {}
        if isinstance(metadata, dict):
            payload = metadata.get("payload")
            if isinstance(payload, dict):
                return payload
        content = record.get("content") or ""
        try:
            import json

            decoded = json.loads(content)
        except Exception as exc:  # pragma: no cover - defensive parsing
            raise MemoryServiceError(f"Invalid memory payload: {exc}") from exc
        payload = decoded.get("payload")
        if not isinstance(payload, dict):
            raise MemoryServiceError("OpenMemory record payload is missing or malformed")
        return payload

    @classmethod
    def _try_decode_payload(cls, record: dict[str, Any]) -> dict[str, Any] | None:
        try:
            return cls._decode_payload(record)
        except MemoryServiceError:
            return None

    @staticmethod
    def _error_detail(response: dict[str, Any]) -> str:
        payload = response.get("json")
        if isinstance(payload, dict):
            detail = payload.get("detail") or payload.get("error")
            if isinstance(detail, str):
                return detail
        return response.get("text", "")

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_statuses: set[int] | None = None,
    ) -> dict[str, Any]:
        import json
        import urllib.error
        import urllib.request

        base_url = self._get_client()
        query = f"?{urlencode(params)}" if params else ""
        url = f"{base_url}{path}{query}"
        body = json.dumps(json_body).encode("utf-8") if json_body is not None else None
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read().decode("utf-8")
                return {"status": response.status, "text": text, "json": self._loads_json(text)}
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8")
            if allow_statuses and exc.code in allow_statuses:
                return {"status": exc.code, "text": text, "json": self._loads_json(text)}
            raise MemoryServiceError(f"OpenMemory request failed ({exc.code}) for {path}: {text}") from exc

    @staticmethod
    def _loads_json(text: str) -> Any:
        import json

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    @staticmethod
    def _build_text_summary(learner_id: str, payload: dict[str, Any], metadata: dict[str, Any]) -> str:
        record_type = metadata.get("record_type")
        if record_type == "snapshot":
            course_count = len(payload.get("courses", []))
            deadline_count = len(payload.get("deadlines", []))
            updated_at = payload.get("updated_at") or metadata.get("updated_at") or "unknown"
            return (
                f"LearnerContext snapshot for {learner_id}. "
                f"Courses={course_count}. Deadlines={deadline_count}. Updated={updated_at}."
            )
        if record_type == "event":
            event_type = payload.get("type", "event")
            timestamp = payload.get("timestamp") or metadata.get("timestamp") or "unknown"
            return f"Learner event for {learner_id}. Type={event_type}. Timestamp={timestamp}."
        return f"Learner memory record for {learner_id}."
