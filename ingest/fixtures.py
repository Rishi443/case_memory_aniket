"""Fixture adapter — load fixtures/ and POST them through /v1/ingest/events."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
DEFAULT_BASE_URL = "http://127.0.0.1:8100"


def load_event_stream(path: Path | None = None) -> dict[str, Any]:
    stream_path = path or (FIXTURES / "event_stream.json")
    return json.loads(stream_path.read_text())


def stream_fixtures_to_ingest(
    *,
    base_url: str = DEFAULT_BASE_URL,
    client: httpx.Client | None = None,
    stream_path: Path | None = None,
) -> dict[str, Any]:
    """POST the fixture event stream to POST /v1/ingest/events.

    When `client` is provided (e.g. TestClient / ASGITransport), `base_url` is
    only used as the request path prefix host.
    """
    stream = load_event_stream(stream_path)
    payload = {
        "source": stream.get("source", "fixture"),
        "events": stream["events"],
    }
    owns_client = client is None
    if owns_client:
        client = httpx.Client(base_url=base_url, timeout=30.0)
    assert client is not None
    try:
        resp = client.post("/v1/ingest/events", json=payload)
        resp.raise_for_status()
        return resp.json()
    finally:
        if owns_client:
            client.close()


def stream_fixtures_in_process(conn, *, stream_path: Path | None = None) -> list[dict[str, str]]:
    """Bypass HTTP — process fixture stream against a bound fact_engine connection."""
    from fact_engine import bind_connection
    from ingest.service import process_batch

    stream = load_event_stream(stream_path)
    with bind_connection(conn):
        return process_batch(
            conn,
            stream.get("source", "fixture"),
            stream["events"],
            written_by="ingest/fixtures",
        )
