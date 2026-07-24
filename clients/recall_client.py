"""Thin httpx client for case-memory recall + clarify_plan (Contract B).

300ms timeout. Any transport/HTTP failure raises MemoryUnavailable so callers
(Verified Actions chat / interceptors) can degrade to ledger-only replies.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

logger = logging.getLogger("clients.recall_client")

DEFAULT_BASE_URL = "http://127.0.0.1:8100"
DEFAULT_TIMEOUT_MS = 300


class MemoryUnavailable(Exception):
    """case-memory is down, slow, or returned an error — soft-fail signal."""

    def __init__(self, message: str = "case-memory unavailable") -> None:
        super().__init__(message)
        self.message = message


class RecallClient:
    """Read-only client for GET /v1/recall and POST /v1/clarify_plan."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_ms: float = DEFAULT_TIMEOUT_MS,
    ) -> None:
        self.base_url = (
            base_url
            or os.environ.get("CASE_MEMORY_URL", DEFAULT_BASE_URL)
        ).rstrip("/")
        self.timeout = timeout_ms / 1000.0

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=self.timeout)

    def recall(
        self,
        case_id: str,
        paths: list[str] | None = None,
        at: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"case_id": case_id}
        if paths is not None:
            params["paths"] = ",".join(paths)
        if at is not None:
            params["at"] = at
        try:
            with self._client() as client:
                resp = client.get("/v1/recall", params=params)
                resp.raise_for_status()
                return resp.json()
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            logger.info("recall soft-fail: %s", exc)
            raise MemoryUnavailable(f"recall failed: {exc}") from exc

    def clarify_plan(self, case_id: str, intent: str) -> dict[str, Any]:
        try:
            with self._client() as client:
                resp = client.post(
                    "/v1/clarify_plan",
                    json={"case_id": case_id, "intent": intent},
                )
                resp.raise_for_status()
                return resp.json()
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            logger.info("clarify_plan soft-fail: %s", exc)
            raise MemoryUnavailable(f"clarify_plan failed: {exc}") from exc
