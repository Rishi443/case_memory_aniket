"""M-9: loan journey graph + turn trace (no Docker required)."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.main import app, set_connection_factory, set_graph_factory, set_model_factory
from db import connect, migrate
from fact_engine import bind_connection, commit_fact
from graph.client import NullGraphClient
from graph.journey import journey_context
from graph.memory import InMemoryGraphClient
from journeys import get_journey, infer_step
from orchestrator import HeuristicModel, run_turn


CASE = "CASE-M9"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    c = connect(":memory:")
    migrate(c)
    with bind_connection(c):
        yield c


@pytest.fixture()
def graph() -> InMemoryGraphClient:
    g = InMemoryGraphClient()
    g.ensure_schema()
    g.seed_journey()
    return g


def test_loan_journey_is_default() -> None:
    j = get_journey()
    assert j["id"] == "loan"
    assert [s["name"] for s in j["steps"]] == [
        "discovery",
        "prequal",
        "docs",
        "underwriting",
        "closing",
    ]


def test_infer_step_uses_stage_fact() -> None:
    step = infer_step({"prefs.contact_channel"}, stage_fact="prequal")
    assert step["name"] == "prequal"


def test_journey_context_missing_slots(conn: sqlite3.Connection) -> None:
    ctx = journey_context(recall_items=[])
    assert ctx.current_step == "discovery"
    assert "prefs.contact_channel" in ctx.missing_requirements


def test_turn_records_interaction_and_builds_trace(
    conn: sqlite3.Connection, graph: InMemoryGraphClient
) -> None:
    result = run_turn(
        CASE,
        "I want a fixed rate",
        model=HeuristicModel(),
        graph=graph,
        turn_id="turn-m9-1",
    )
    assert result.graph == "memory"
    assert result.journey is not None
    assert result.journey["journey_id"] == "loan"
    kinds = [s["kind"] for s in result.trace["steps"]]
    assert kinds[:2] == ["recall", "journey"]
    assert "propose" in kinds
    assert "clarify" in kinds
    assert "graph_record" in kinds
    assert any(t["turn_id"] == "turn-m9-1" for t in graph.recent_interactions(CASE))


def test_turn_soft_degrades_without_graph(conn: sqlite3.Connection) -> None:
    result = run_turn(
        CASE,
        "I prefer an ARM",
        model=HeuristicModel(),
        graph=NullGraphClient(),
    )
    assert result.graph == "null"
    kinds = [s["kind"] for s in result.trace["steps"]]
    assert "journey" in kinds
    assert "recall" in kinds
    record = next(s for s in result.trace["steps"] if s["kind"] == "graph_record")
    assert record["available"] is False


def test_journey_injected_into_model(
    conn: sqlite3.Connection, graph: InMemoryGraphClient
) -> None:
    calls: list[dict[str, Any]] = []

    class Capture:
        name = "capture"

        def extract(
            self,
            *,
            user_message: str,
            recall_json: str,
            journey_json: str | None = None,
        ) -> dict[str, Any]:
            calls.append({"journey_json": journey_json, "recall_json": recall_json})
            return {
                "intent": "prequal",
                "propose_facts": [{"path": "prefs.rate_type", "value": "fixed"}],
                "reply_draft": "ok",
            }

    commit_fact(
        CASE,
        "stage",
        "prequal",
        "hard",
        "los",
        2,
        "los-stage",
        "los-sync",
    )
    run_turn(CASE, "fixed please", model=Capture(), graph=graph)
    assert calls and calls[0]["journey_json"]
    assert "prequal" in calls[0]["journey_json"]


def test_ask_ui_and_turn_trace_http(
    conn: sqlite3.Connection, graph: InMemoryGraphClient
) -> None:
    set_connection_factory(lambda: conn)
    set_graph_factory(lambda: graph)
    set_model_factory(HeuristicModel)
    with TestClient(app) as client:
        ask = client.get("/ask")
        assert ask.status_code == 200
        assert "Reasoning trace" in ask.text
        assert "/v1/turns" in ask.text
        resp = client.post(
            "/v1/turns",
            json={"case_id": CASE, "message": "I want a fixed rate purchase"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "trace" in body and body["trace"]["steps"]
        assert body["journey"]["journey_id"] == "loan"
