"""M-5 acceptance: timeline shows supersession with provenance; demo UI has source badges."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from fact_engine import bind_connection, commit_fact, using_now
from ingest.fixtures import load_event_stream

CASE = "CASE-1001"


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    with TestClient(create_app(str(tmp_path / "timeline.db"))) as c:
        yield c


def _ingest_fixture_stream(client: TestClient) -> None:
    stream = load_event_stream()
    resp = client.post(
        "/v1/ingest/events",
        json={"source": stream["source"], "events": stream["events"]},
    )
    assert resp.status_code == 200
    assert all(r["status"] == "committed" for r in resp.json()["results"])


def test_timeline_supersession_visible(client: TestClient) -> None:
    """History includes superseded rows; exactly one live row per path."""
    _ingest_fixture_stream(client)

    resp = client.get(f"/v1/cases/{CASE}/timeline")
    assert resp.status_code == 200
    body = resp.json()
    assert body["case_id"] == CASE

    stage_rows = [e for e in body["entries"] if e["path"] == "stage"]
    assert len(stage_rows) >= 2, "fixture stream supersedes stage multiple times"

    superseded = [e for e in stage_rows if e["status"] == "superseded"]
    live = [e for e in stage_rows if e["status"] == "live"]
    assert len(live) == 1
    assert len(superseded) == len(stage_rows) - 1
    for e in superseded:
        assert e["invalid_at"] is not None
    assert live[0]["invalid_at"] is None

    # Single live row per every path in the timeline.
    for path in {e["path"] for e in body["entries"]}:
        assert sum(1 for e in body["entries"] if e["path"] == path and e["status"] == "live") <= 1

    # Chronological ordering by valid_from.
    stamps = [e["valid_from"] for e in body["entries"]]
    assert stamps == sorted(stamps)


def test_timeline_provenance_and_audit(client: TestClient) -> None:
    """Every entry carries source-badge data; audit trail shows commit + supersede."""
    _ingest_fixture_stream(client)
    body = client.get(f"/v1/cases/{CASE}/timeline").json()

    for e in body["entries"]:
        assert e["source"] in {"ledger", "los", "chat", "tool", "fixture"}
        assert e["authority"] in {1, 2, 3}
        assert e["source_ref"]
        assert e["written_by"]

    ops = {a["op"] for a in body["audit"]}
    assert "commit" in ops
    assert "supersede" in ops


def test_timeline_chat_superseded_by_los(client: TestClient) -> None:
    """The demo arc: chat asserts a pref, LOS supersedes it, both visible with sources."""
    case = "CASE-ARC"
    resp = client.post(
        "/v1/facts:propose",
        json={"case_id": case, "path": "prefs.rate_type", "value": "arm", "turn_id": "turn-1"},
    )
    assert resp.status_code == 200

    # LOS sync supersedes the chat fact (authority 2 > 1).
    conn = client.app.state.db
    with bind_connection(conn), using_now("2026-07-05T09:00:00Z"):
        commit_fact(case, "prefs.rate_type", "fixed", "soft", "los", 2, "los-sync-1", "los-sync")

    body = client.get(f"/v1/cases/{case}/timeline").json()
    rows = [e for e in body["entries"] if e["path"] == "prefs.rate_type"]
    assert len(rows) == 2

    chat_row = next(e for e in rows if e["source"] == "chat")
    los_row = next(e for e in rows if e["source"] == "los")
    assert chat_row["status"] == "superseded"
    assert chat_row["value"] == "arm"
    assert los_row["status"] == "live"
    assert los_row["value"] == "fixed"


def test_timeline_shows_reject_audit(client: TestClient) -> None:
    """A rejected hard-field propose is visible in the timeline audit, value never stored."""
    case = "CASE-REJECT"
    resp = client.post(
        "/v1/facts:propose",
        json={"case_id": case, "path": "loan.amount", "value": 500000, "turn_id": "turn-x"},
    )
    assert resp.status_code == 409

    body = client.get(f"/v1/cases/{case}/timeline").json()
    assert body["entries"] == []
    rejects = [a for a in body["audit"] if a["op"] == "reject"]
    assert len(rejects) == 1
    assert "soft" in rejects[0]["reason"]


def test_timeline_pinned_marker(client: TestClient) -> None:
    """Pinned rate_lock facts expose pinned_until for the UI marker."""
    _ingest_fixture_stream(client)
    body = client.get(f"/v1/cases/{CASE}/timeline").json()
    lock_rows = [e for e in body["entries"] if e["path"].startswith("rate_lock.")]
    assert lock_rows, "fixture stream sets a rate lock"
    assert all(e["pinned_until"] is not None for e in lock_rows)


def test_demo_ui_served_with_source_badges(client: TestClient) -> None:
    """Demo page renders server-assembled entries; badge styling per source class exists."""
    resp = client.get("/demo")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    html = resp.text
    # Source badge styling for every source class.
    for source in ("ledger", "los", "tool", "chat", "fixture"):
        assert f".badge.{source}" in html
    # Supersession is visually distinguished.
    assert "superseded" in html
    # UI fetches the server-assembled timeline — no status computation client-side.
    assert "/timeline" in html
    assert "e.status" in html  # renders the server-computed status verbatim
