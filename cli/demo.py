"""Load fixtures through commit_fact and print recall with provenance."""

from __future__ import annotations

import json
from pathlib import Path

from db import connect, migrate
from fact_engine import bind_connection, commit_fact, recall, using_now
from fact_engine.paths import SOURCE_AUTHORITY, resolve_field_class

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"


def _authority_for(body: dict) -> tuple[str, int]:
    """Fixture events mimic an authority_source; store as source=fixture with that authority."""
    mimicked = body.get("authority_source", "los")
    return "fixture", SOURCE_AUTHORITY[mimicked]


def load_event_stream(conn) -> str:
    stream = json.loads((FIXTURES / "event_stream.json").read_text())
    case_id = stream["case_id"]
    for event in stream["events"]:
        body = event["body"]
        path = body["path"]
        field_class = body.get("field_class") or resolve_field_class(path)
        source, authority = _authority_for(body)
        pinned_until = None
        if body.get("pinned"):
            pinned_until = body.get("pinned_until") or "9999-12-31T23:59:59Z"
        with using_now(event["at"]):
            commit_fact(
                case_id,
                path,
                body["value"],
                field_class,
                source,
                authority,
                event["event_id"],
                written_by="fixtures/event_stream",
                pinned_until=pinned_until,
            )
    return case_id


def load_case_snapshot_prefs(case_id: str) -> None:
    """Seed a soft chat preference so demo shows provenance across authorities."""
    with using_now("2026-07-01T11:00:00Z"):
        commit_fact(
            case_id,
            "prefs.rate_type",
            "fixed",
            "soft",
            "chat",
            1,
            "turn-demo-1",
            written_by="cli.demo",
        )


def main() -> None:
    conn = connect(":memory:")
    migrate(conn)
    with bind_connection(conn):
        case_id = load_event_stream(conn)
        load_case_snapshot_prefs(case_id)
        result = recall(case_id)
        print(f"case_id={result.case_id} facts={len(result.facts)}")
        for item in result.facts:
            pin = f" pinned_until={item.pinned_until}" if item.pinned_until else ""
            print(
                f"  {item.path}={item.value!r} "
                f"source={item.source} authority={item.authority} "
                f"ref={item.source_ref} valid_from={item.valid_from}{pin}"
            )


if __name__ == "__main__":
    main()
