from __future__ import annotations

import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


class N8nError(RuntimeError):
    pass


class N8nDataTable:
    def __init__(self, base_url: str, api_key: str, table_id: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.table_id = table_id

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = Request(
            self.base_url + "/api/v1" + path,
            data=data,
            method=method,
            headers={
                "X-N8N-API-KEY": self.api_key,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        for attempt in range(3):
            try:
                with urlopen(request, timeout=10) as response:
                    body = response.read(512_000)
                    return json.loads(body) if body else None
            except HTTPError as exc:
                if exc.code not in (429, 502, 503, 504) or attempt == 2:
                    raise N8nError(f"n8n API returned HTTP {exc.code}") from None
            except (URLError, TimeoutError) as exc:
                if attempt == 2:
                    raise N8nError(f"n8n API unavailable: {type(exc).__name__}") from None
            time.sleep(1 << attempt)
        raise AssertionError("unreachable")

    def approved(self, limit: int = 20) -> list[dict[str, Any]]:
        filter_ = {"type": "and", "filters": [{"columnName": "status", "condition": "eq", "value": "approved"}]}
        query = urlencode({"limit": limit, "filter": json.dumps(filter_, separators=(",", ":"))})
        path = f"/data-tables/{quote(self.table_id)}/rows?{query}"
        response = self._request("GET", path)
        return response.get("data", [])

    def update_if_status(self, request_id: str, old_status: str, data: dict[str, Any]) -> bool:
        path = f"/data-tables/{quote(self.table_id)}/rows/update"
        filter_ = {
            "type": "and",
            "filters": [
                {"columnName": "request_id", "condition": "eq", "value": request_id},
                {"columnName": "status", "condition": "eq", "value": old_status},
            ],
        }
        result = self._request("PATCH", path, {"filter": filter_, "data": data, "returnData": True})
        return isinstance(result, list) and len(result) == 1
