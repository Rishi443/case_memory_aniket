"""Memgraph adapter and loan journey configuration without Docker."""

from graph.journey import journey_context
from graph.memory import InMemoryGraphClient
from journeys import get_journey, infer_step


def test_loan_journey_is_default() -> None:
    journey = get_journey()
    assert journey["id"] == "loan"
    assert [step["name"] for step in journey["steps"]] == [
        "discovery",
        "prequal",
        "docs",
        "underwriting",
        "closing",
    ]


def test_infer_step_prefers_authoritative_stage() -> None:
    step = infer_step({"prefs.contact_channel"}, stage_fact="prequal")
    assert step["name"] == "prequal"


def test_journey_context_reports_missing_requirements() -> None:
    context = journey_context(recall_items=[])
    assert context.current_step == "discovery"
    assert "prefs.contact_channel" in context.missing_requirements


def test_in_memory_graph_records_interactions() -> None:
    graph = InMemoryGraphClient()
    graph.ensure_schema()
    graph.seed_journey()
    graph.record_interaction(
        case_id="CASE-GRAPH",
        turn_id="turn-1",
        intent="prequal",
        message_preview="I prefer fixed",
        journey_step="discovery",
    )
    interactions = graph.recent_interactions("CASE-GRAPH")
    assert interactions[0]["turn_id"] == "turn-1"
    assert interactions[0]["journey_step"] == "discovery"
