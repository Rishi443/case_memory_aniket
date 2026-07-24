"""Load fixtures through POST /v1/ingest/events and print recall with provenance."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import create_app
from fact_engine import bind_connection, commit_fact, recall, using_now
from ingest.fixtures import stream_fixtures_to_ingest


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
    with TestClient(create_app(":memory:")) as client:
        result = stream_fixtures_to_ingest(client=client)
        statuses = [r["status"] for r in result["results"]]
        print(f"ingest committed={statuses.count('committed')} results={len(statuses)}")

        conn = client.app.state.db
        with bind_connection(conn):
            case_id = "CASE-1001"
            load_case_snapshot_prefs(case_id)
            recalled = recall(case_id)
            print(f"case_id={recalled.case_id} facts={len(recalled.facts)}")
            for item in recalled.facts:
                pin = f" pinned_until={item.pinned_until}" if item.pinned_until else ""
                print(
                    f"  {item.path}={item.value!r} "
                    f"source={item.source} authority={item.authority} "
                    f"ref={item.source_ref} valid_from={item.valid_from}{pin}"
                )


if __name__ == "__main__":
    main()
