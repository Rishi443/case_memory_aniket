from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from db import connect, migrate

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
SCHEMA_SQL = (ROOT / "migrations" / "001_schema.sql").read_text()

REQUIRED_TABLES = {
    "facts",
    "fact_audit",
    "case_state",
    "dialog_summaries",
    "consumed_events",
}

FACTS_COLUMNS = {
    "fact_id",
    "case_id",
    "path",
    "value",
    "field_class",
    "source",
    "authority",
    "source_ref",
    "written_by",
    "valid_from",
    "invalid_at",
    "pinned_until",
}


@pytest.fixture()
def conn() -> sqlite3.Connection:
    c = connect(":memory:")
    migrate(c)
    return c


def test_migrate_creates_required_tables(conn: sqlite3.Connection) -> None:
    names = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert REQUIRED_TABLES <= names


def test_facts_columns_match_spec(conn: sqlite3.Connection) -> None:
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(facts)").fetchall()
    }
    assert cols == FACTS_COLUMNS


def test_schema_sql_is_applied_verbatim() -> None:
    """Migration file must contain the frozen §4.1 DDL (minus comments drift)."""
    assert "CREATE TABLE facts (" in SCHEMA_SQL
    assert "CREATE TABLE fact_audit (" in SCHEMA_SQL
    assert "CREATE TABLE case_state (" in SCHEMA_SQL
    assert "CREATE TABLE dialog_summaries (" in SCHEMA_SQL
    assert "CREATE TABLE consumed_events (" in SCHEMA_SQL
    assert "CREATE INDEX idx_facts_live ON facts(case_id, path) WHERE invalid_at IS NULL" in SCHEMA_SQL
    assert "CHECK (field_class IN ('hard','link','soft'))" in SCHEMA_SQL
    assert "CHECK (source IN ('ledger','los','chat','tool','fixture'))" in SCHEMA_SQL
    assert "CHECK (op IN ('commit','supersede','reject','forget'))" in SCHEMA_SQL


def test_fixtures_load() -> None:
    snapshot = json.loads((FIXTURES / "case_snapshot.json").read_text())
    stream = json.loads((FIXTURES / "event_stream.json").read_text())

    assert snapshot["case_id"] == "CASE-1001"
    assert "snapshot" in snapshot
    assert set(snapshot["snapshot"]) >= {
        "borrowers",
        "property",
        "loan",
        "stage",
        "conditions",
        "rate_lock",
        "prefs",
        "open_questions",
    }

    events = stream["events"]
    assert 10 <= len(events) <= 15
    types = {e["type"] for e in events}
    assert {
        "doc.received",
        "condition.status_changed",
        "rate_lock.set",
        "stage.changed",
    } <= types
    for e in events:
        assert {"event_id", "type", "case_id", "body", "at"} <= set(e)
        assert "path" in e["body"] and "value" in e["body"]


def test_case_state_roundtrip(conn: sqlite3.Connection) -> None:
    snapshot = json.loads((FIXTURES / "case_snapshot.json").read_text())
    conn.execute(
        "INSERT INTO case_state(case_id, snapshot, source, as_of) VALUES (?, ?, ?, ?)",
        (
            snapshot["case_id"],
            json.dumps(snapshot["snapshot"]),
            snapshot["source"],
            snapshot["as_of"],
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM case_state WHERE case_id = ?", (snapshot["case_id"],)
    ).fetchone()
    assert row is not None
    assert json.loads(row["snapshot"])["loan"]["amount"] == 425000
