"""M-6: VA outbox adapter + recall client + e2e bridge tests."""

from __future__ import annotations

import json
import socket
import sqlite3
import threading
import time
from datetime import datetime, timezone

import httpx
import pytest
import uvicorn

from clients.recall_client import MemoryUnavailable, RecallClient
from db import migrate
from ingest import va_outbox
from tests.support.memory_app import create_memory_app

# Minimal VA §5.1 schema (only what the outbox reads).
VA_SCHEMA = """
CREATE TABLE actions (
  action_id TEXT PRIMARY KEY,
  loan_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  action_type TEXT NOT NULL,
  tier INTEGER NOT NULL,
  shape TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  payload TEXT NOT NULL,
  state TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  body TEXT NOT NULL,
  at TEXT NOT NULL,
  consumed_at TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_server(app) -> tuple[uvicorn.Server, threading.Thread, str]:
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{base}/healthz", timeout=0.05).status_code == 200:
                return server, thread, base
        except httpx.HTTPError:
            time.sleep(0.02)
    raise RuntimeError("memory harness failed to start")


def _stop_server(server: uvicorn.Server, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=2)


def _seed_va_completed(
    db_path: str, *, action_id: str = "act-doc-1", loan_id: str = "CASE-1001"
) -> int:
    conn = sqlite3.connect(db_path)
    conn.executescript(VA_SCHEMA)
    at = _now()
    conn.execute(
        """
        INSERT INTO actions(
          action_id, loan_id, session_id, action_type, tier, shape,
          idempotency_key, payload, state, created_at
        ) VALUES (?, ?, 'sess-1', 'submit_document', 2, 'async', ?, '{}', 'completed', ?)
        """,
        (action_id, loan_id, f"idem-{action_id}", at),
    )
    body = json.dumps(
        {
            "from_state": "working",
            "to_state": "completed",
            "cause": "webhook",
            "detail": {},
        },
        sort_keys=True,
    )
    cur = conn.execute(
        "INSERT INTO events(action_id, event_type, body, at) VALUES (?, 'transition', ?, ?)",
        (action_id, body, at),
    )
    # Also seed a non-terminal transition that must be consumed-but-skipped.
    conn.execute(
        "INSERT INTO events(action_id, event_type, body, at) VALUES (?, 'transition', ?, ?)",
        (
            action_id,
            json.dumps(
                {
                    "from_state": "pending",
                    "to_state": "gated",
                    "cause": "gate",
                    "detail": {},
                },
                sort_keys=True,
            ),
            at,
        ),
    )
    conn.commit()
    event_id = int(cur.lastrowid)
    conn.close()
    return event_id


def test_recall_client_soft_fail_on_unreachable() -> None:
    client = RecallClient(base_url="http://127.0.0.1:9", timeout_ms=50)
    with pytest.raises(MemoryUnavailable):
        client.recall(case_id="CASE-1001")


def test_recall_client_soft_fail_on_http_error() -> None:
    from fastapi import FastAPI, HTTPException

    app = FastAPI()

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/recall")
    def boom() -> None:
        raise HTTPException(status_code=503, detail="down")

    server, thread, base = _start_server(app)
    try:
        rc = RecallClient(base_url=base, timeout_ms=500)
        with pytest.raises(MemoryUnavailable):
            rc.recall(case_id="CASE-x")
    finally:
        _stop_server(server, thread)


def test_map_outbox_completed_to_section_4_4() -> None:
    event = {
        "id": 42,
        "action_id": "act-9",
        "body": json.dumps(
            {
                "from_state": "working",
                "to_state": "completed",
                "cause": "webhook",
                "detail": {},
            }
        ),
        "at": "2026-07-24T12:00:00Z",
    }
    action = {
        "loan_id": "CASE-1001",
        "action_type": "submit_document",
    }
    mapped = va_outbox.map_outbox_row(event, action)
    assert mapped is not None
    assert mapped["event_id"] == "42"
    assert mapped["type"] == "action.completed"
    assert mapped["case_id"] == "CASE-1001"
    assert mapped["body"]["authority_source"] == "ledger"
    assert mapped["body"]["action_id"] == "act-9"
    assert mapped["body"]["path"] == "conditions.COND-INCOME.status"
    assert mapped["body"]["value"] == "received"


def test_map_skips_non_terminal() -> None:
    event = {
        "id": 1,
        "action_id": "act-1",
        "body": json.dumps(
            {
                "from_state": "pending",
                "to_state": "gated",
                "cause": "gate",
                "detail": {},
            }
        ),
        "at": "2026-07-24T12:00:00Z",
    }
    action = {"loan_id": "CASE-1001", "action_type": "submit_document"}
    assert va_outbox.map_outbox_row(event, action) is None


def test_va_outbox_noop_without_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VA_LEDGER_DB", raising=False)
    result = va_outbox.poll_once()
    assert result["status"] == "skipped"
    assert result["posted"] == 0


def test_va_outbox_soft_fail_when_memory_down(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    va_db = tmp_path / "va_ledger.db"
    _seed_va_completed(str(va_db))
    monkeypatch.setenv("VA_LEDGER_DB", str(va_db))
    result = va_outbox.poll_once(case_memory_url="http://127.0.0.1:9")
    assert result["status"] == "soft_fail"
    assert result["posted"] == 0
    # Unconsumed for retry
    vconn = sqlite3.connect(str(va_db))
    pending = vconn.execute(
        "SELECT COUNT(*) FROM events WHERE consumed_at IS NULL"
    ).fetchone()[0]
    vconn.close()
    assert pending >= 1


def test_e2e_ledger_completed_becomes_ledger_fact(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ledger action.completed → fact with source=ledger and source_ref=action_id."""
    va_db = tmp_path / "va_ledger.db"
    action_id = "act-e2e-1"
    _seed_va_completed(str(va_db), action_id=action_id, loan_id="CASE-1001")

    mem_path = tmp_path / "memory.db"
    mem_conn = sqlite3.connect(str(mem_path), check_same_thread=False)
    mem_conn.row_factory = sqlite3.Row
    migrate(mem_conn)
    app = create_memory_app(mem_conn)
    server, thread, base = _start_server(app)
    try:
        monkeypatch.setenv("VA_LEDGER_DB", str(va_db))
        result = va_outbox.poll_once(case_memory_url=base)
        assert result["status"] == "ok"
        assert result["posted"] == 1
        assert result["consumed"] == 2  # completed + skipped gated

        client = RecallClient(base_url=base, timeout_ms=1000)
        recalled = client.recall(case_id="CASE-1001")
        facts = {f["path"]: f for f in recalled["facts"]}
        assert "conditions.COND-INCOME.status" in facts
        fact = facts["conditions.COND-INCOME.status"]
        assert fact["source"] == "ledger"
        assert fact["source_ref"] == action_id
        assert fact["authority"] == 3
        assert fact["value"] == "received"

        vconn = sqlite3.connect(str(va_db))
        unconsumed = vconn.execute(
            "SELECT COUNT(*) FROM events WHERE consumed_at IS NULL"
        ).fetchone()[0]
        vconn.close()
        assert unconsumed == 0

        result2 = va_outbox.poll_once(case_memory_url=base)
        assert result2["posted"] == 0
    finally:
        _stop_server(server, thread)
        mem_conn.close()


def test_e2e_kill_memory_mid_run_client_soft_fails(tmp_path) -> None:
    """Kill case-memory mid-run → MemoryUnavailable (VA chat catches this)."""
    mem_path = tmp_path / "memory.db"
    mem_conn = sqlite3.connect(str(mem_path), check_same_thread=False)
    mem_conn.row_factory = sqlite3.Row
    migrate(mem_conn)
    app = create_memory_app(mem_conn)
    server, thread, base = _start_server(app)
    try:
        client = RecallClient(base_url=base, timeout_ms=500)
        assert client.recall(case_id="CASE-1001")["facts"] == []

        _stop_server(server, thread)

        with pytest.raises(MemoryUnavailable):
            client.recall(case_id="CASE-1001")
    finally:
        _stop_server(server, thread)
        mem_conn.close()
