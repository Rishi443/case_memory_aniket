"""M-2 ingest acceptance tests (§8 test_ingest_idempotent + mapping coverage)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from db import connect, migrate
from fact_engine import bind_connection, recall
from ingest.fixtures import load_event_stream, stream_fixtures_to_ingest
from ingest.mapping import EVENT_TYPE_MAP, EVENT_TYPES
from ingest.service import process_batch

# §4.4 closed set — must match EVENT_TYPE_MAP keys
SPEC_EVENT_TYPES = frozenset(
    {
        "condition.status_changed",
        "doc.received",
        "rate_lock.set",
        "stage.changed",
        "action.completed",
        "action.failed",
    }
)


@pytest.fixture()
def conn() -> sqlite3.Connection:
    c = connect(":memory:")
    migrate(c)
    with bind_connection(c):
        yield c


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    db_path = str(tmp_path / "ingest.db")
    with TestClient(create_app(db_path)) as c:
        yield c


def _snapshot_db(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    """Comparable DB state for idempotency (exclude volatile fact_id uuids via content cols)."""
    facts = conn.execute(
        "SELECT case_id, path, value, field_class, source, authority, source_ref, "
        "written_by, valid_from, invalid_at, pinned_until FROM facts ORDER BY case_id, path, valid_from"
    ).fetchall()
    audit = conn.execute(
        "SELECT fact_id IS NOT NULL, case_id, op, reason, before, after, actor, at "
        "FROM fact_audit ORDER BY id"
    ).fetchall()
    consumed = conn.execute(
        "SELECT source, event_id, at FROM consumed_events ORDER BY source, event_id"
    ).fetchall()
    return {
        "facts": [tuple(r) for r in facts],
        "audit": [tuple(r) for r in audit],
        "consumed": [tuple(r) for r in consumed],
    }


def test_mapping_covers_every_section_4_4_event_type() -> None:
    assert EVENT_TYPES == SPEC_EVENT_TYPES
    assert frozenset(EVENT_TYPE_MAP) == SPEC_EVENT_TYPES
    for event_type, mapping in EVENT_TYPE_MAP.items():
        assert mapping.field_class in {"hard", "link", "soft"}
        assert mapping.authority in {1, 2, 3}
        if event_type == "stage.changed":
            assert mapping.path == "stage"
        if event_type.startswith("action."):
            assert mapping.authority == 3
        else:
            assert mapping.authority == 2


def test_ingest_idempotent(conn: sqlite3.Connection) -> None:
    """Same batch twice → identical DB state; second response all duplicate."""
    stream = load_event_stream()
    source = stream["source"]
    events = stream["events"]

    first = process_batch(conn, source, events, written_by="test/ingest")
    assert first
    assert all(r["status"] == "committed" for r in first)
    state_after_first = _snapshot_db(conn)

    second = process_batch(conn, source, events, written_by="test/ingest")
    assert len(second) == len(first)
    assert all(r["status"] == "duplicate" for r in second)
    assert _snapshot_db(conn) == state_after_first

    # One consumed row per event_id; facts unchanged on replay.
    n_events = len({e["event_id"] for e in events})
    n_consumed = conn.execute("SELECT COUNT(*) AS n FROM consumed_events").fetchone()["n"]
    assert n_consumed == n_events


def test_ingest_http_idempotent(client: TestClient) -> None:
    stream = load_event_stream()
    payload = {"source": stream["source"], "events": stream["events"]}

    r1 = client.post("/v1/ingest/events", json=payload)
    assert r1.status_code == 200
    body1 = r1.json()["results"]
    assert all(x["status"] == "committed" for x in body1)

    r2 = client.post("/v1/ingest/events", json=payload)
    assert r2.status_code == 200
    body2 = r2.json()["results"]
    assert all(x["status"] == "duplicate" for x in body2)
    assert [x["event_id"] for x in body1] == [x["event_id"] for x in body2]


def test_fixture_adapter_streams_through_endpoint(client: TestClient) -> None:
    result = stream_fixtures_to_ingest(client=client)
    statuses = [r["status"] for r in result["results"]]
    assert statuses
    assert all(s == "committed" for s in statuses)

    # Replay via adapter → all duplicate
    again = stream_fixtures_to_ingest(client=client)
    assert all(r["status"] == "duplicate" for r in again["results"])


def test_mapping_used_for_each_spec_type(conn: sqlite3.Connection) -> None:
    """Every §4.4 type can be ingested via the mapping table (path from map or body)."""
    case_id = "CASE-MAP"
    samples = [
        {
            "event_id": "map-stage",
            "type": "stage.changed",
            "case_id": case_id,
            "body": {"value": "docs", "authority_source": "los"},
            "at": "2026-07-10T10:00:00Z",
        },
        {
            "event_id": "map-cond",
            "type": "condition.status_changed",
            "case_id": case_id,
            "body": {
                "path": "conditions.COND-INCOME.status",
                "value": "outstanding",
                "authority_source": "los",
            },
            "at": "2026-07-10T10:01:00Z",
        },
        {
            "event_id": "map-doc",
            "type": "doc.received",
            "case_id": case_id,
            "body": {
                "path": "conditions.COND-INCOME.status",
                "value": "received",
                "authority_source": "los",
            },
            "at": "2026-07-10T10:02:00Z",
        },
        {
            "event_id": "map-lock",
            "type": "rate_lock.set",
            "case_id": case_id,
            "body": {
                "path": "rate_lock.status",
                "value": "locked",
                "authority_source": "los",
                "pinned": True,
            },
            "at": "2026-07-10T10:03:00Z",
        },
        {
            "event_id": "map-done",
            "type": "action.completed",
            "case_id": case_id,
            "body": {
                "path": "stage",
                "value": "underwriting",
                "authority_source": "ledger",
            },
            "at": "2026-07-10T10:04:00Z",
        },
        {
            "event_id": "map-fail",
            "type": "action.failed",
            "case_id": case_id,
            "body": {
                "path": "conditions.COND-TITLE.status",
                "value": "outstanding",
                "authority_source": "ledger",
            },
            "at": "2026-07-10T10:05:00Z",
        },
    ]
    assert {e["type"] for e in samples} == SPEC_EVENT_TYPES

    results = process_batch(conn, "fixture", samples, written_by="test/mapping")
    assert all(r["status"] == "committed" for r in results), results

    # Mapping field_class/authority applied
    for event_type, mapping in EVENT_TYPE_MAP.items():
        assert mapping.field_class == "hard"

    recalled = recall(case_id)
    paths = {f.path for f in recalled.facts}
    assert "stage" in paths
    assert "rate_lock.status" in paths
    lock = next(f for f in recalled.facts if f.path == "rate_lock.status")
    assert lock.pinned_until is not None
    # Last stage write was action.completed at ledger authority 3
    stage = next(f for f in recalled.facts if f.path == "stage")
    assert stage.authority == 3
    assert stage.value == "underwriting"


def test_unknown_type_rejected(conn: sqlite3.Connection) -> None:
    results = process_batch(
        conn,
        "fixture",
        [
            {
                "event_id": "bad-1",
                "type": "not.a.real.type",
                "case_id": "CASE-X",
                "body": {"path": "stage", "value": "docs"},
                "at": "2026-07-10T00:00:00Z",
            }
        ],
    )
    assert results[0]["status"] == "rejected"
    assert conn.execute("SELECT COUNT(*) AS n FROM consumed_events").fetchone()["n"] == 0
