#!/usr/bin/env python3
"""Loan e2e for M-9: fixture seed → journey → turn → trace (graph soft-degrades).

Usage:
  make e2e-ask
  # optional: make graph-up first for live Memgraph; wiki enrichment is optional
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("CASE_MEMORY_JOURNEY", "loan")


def main() -> int:
    from fastapi.testclient import TestClient

    from api.main import create_app, set_graph_factory, set_model_factory
    from graph.memory import InMemoryGraphClient
    from ingest.fixtures import stream_fixtures_to_ingest
    from orchestrator.model import HeuristicModel

    # Prefer live Memgraph when up; otherwise in-memory graph so e2e still proves
    # journey/trace without Docker.
    graph: object
    try:
        from graph.client import get_graph_client

        live = get_graph_client()
        if getattr(live, "name", "null") == "memgraph":
            graph = live
            print("graph: memgraph (live)")
        else:
            graph = InMemoryGraphClient()
            graph.ensure_schema()
            graph.seed_journey()
            print("graph: memory (Memgraph soft-degraded)")
    except Exception as exc:  # noqa: BLE001
        graph = InMemoryGraphClient()
        graph.ensure_schema()
        graph.seed_journey()
        print(f"graph: memory ({exc})")

    set_graph_factory(lambda g=graph: g)
    set_model_factory(HeuristicModel)

    db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db.close()
    os.environ["CASE_MEMORY_DB"] = db.name
    app = create_app(db.name)

    with TestClient(app) as client:
        seeded = stream_fixtures_to_ingest(client=client)
        print(f"fixture ingest: {len(seeded.get('results', seeded) if isinstance(seeded, dict) else seeded)} event results")

        resp = client.post(
            "/v1/turns",
            json={
                "case_id": "CASE-1001",
                "message": "I want a fixed rate for a purchase",
            },
        )
        if resp.status_code != 200:
            print("turn failed:", resp.status_code, resp.text)
            return 1
        body = resp.json()

    kinds = [s.get("kind") for s in (body.get("trace") or {}).get("steps") or []]
    print("reply:\n", body.get("reply"))
    print("intent:", body.get("intent"), "model:", body.get("model"), "graph:", body.get("graph"))
    print("journey step:", (body.get("journey") or {}).get("current_step"))
    print("trace kinds:", kinds)

    required = {"recall", "journey", "propose", "clarify", "graph_record"}
    missing = required - set(kinds)
    if missing:
        print("FAIL: missing trace steps:", missing)
        return 1
    journey_step = next(s for s in body["trace"]["steps"] if s["kind"] == "journey")
    if not journey_step.get("summary"):
        print("FAIL: empty journey summary")
        return 1
    print("OK — loan e2e trace includes journey reasoning")
    print(json.dumps({"trace_steps": kinds, "journey": body.get("journey")}, indent=2, default=str)[:1200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
