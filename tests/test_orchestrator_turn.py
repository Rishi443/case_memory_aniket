"""M-8: orchestrator turn loop — recall → extract → clarify → propose → reply."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.main import app, set_connection_factory, set_model_factory
from db import connect, migrate
from fact_engine import bind_connection, commit_fact, recall
from orchestrator import HeuristicModel, run_turn
from orchestrator.model import ClaudeModel, _parse_model_json


CASE = "CASE-TURN"


class FakeClaude:
    """Injectable model for tests — pretends to be Claude."""

    name = "claude"

    def __init__(self, payload: dict[str, Any]):
        self.payload = payload
        self.calls: list[dict[str, str]] = []

    def extract(
        self,
        *,
        user_message: str,
        recall_json: str,
        journey_json: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "user_message": user_message,
                "recall_json": recall_json,
                "journey_json": journey_json,
            }
        )
        return dict(self.payload)


@pytest.fixture()
def conn() -> sqlite3.Connection:
    c = connect(":memory:")
    migrate(c)
    with bind_connection(c):
        yield c


@pytest.fixture()
def client(conn: sqlite3.Connection):
    set_connection_factory(lambda: conn)

    def _fresh() -> sqlite3.Connection:
        c = connect(":memory:")
        migrate(c)
        return c

    with TestClient(app) as c:
        yield c
    set_connection_factory(_fresh)
    set_model_factory(HeuristicModel)


def test_heuristic_turn_commits_soft_pref(conn: sqlite3.Connection) -> None:
    result = run_turn(CASE, "I want a fixed rate", model=HeuristicModel())
    assert result.model == "heuristic"
    assert result.intent == "prequal"
    committed = [p for p in result.proposes if p["status"] == "committed"]
    assert any(p["path"] == "prefs.rate_type" and p["value"] == "fixed" for p in committed)
    live = recall(CASE, paths=["prefs.rate_type"])
    assert live.facts[0].value == "fixed"
    assert live.facts[0].source == "chat"
    assert live.facts[0].authority == 1


def test_clarify_blocks_guess_when_slots_missing(conn: sqlite3.Connection) -> None:
    # prequal needs purpose + address + rate_type — only rate_type will be filled
    result = run_turn(CASE, "I prefer an ARM", model=HeuristicModel())
    assert result.clarify is not None
    assert result.clarify["ready"] is False
    assert "I still need" in result.reply
    missing_paths = {m["path"] for m in result.clarify["missing_slots"]}
    assert "loan.purpose" in missing_paths
    assert "property.address_id" in missing_paths


def test_secure_intent_routes_away_from_chat(conn: sqlite3.Connection) -> None:
    fake = FakeClaude(
        {
            "intent": "general",
            "propose_facts": [],
            "reply_draft": "This must never be called.",
        }
    )
    result = run_turn(CASE, "I need to update my income / salary", model=fake)
    assert result.intent == "income_update"
    assert result.model == "policy"
    assert result.clarify is not None
    assert result.clarify["ready"] is False
    assert "secure capture" in result.reply.lower()
    assert fake.calls == []


def test_ssn_never_sent_to_model_or_echoed(conn: sqlite3.Connection) -> None:
    fake = FakeClaude(
        {
            "intent": "general",
            "propose_facts": [],
            "reply_draft": "This must never be called.",
        }
    )
    result = run_turn(CASE, "my SSN is 123-45-6789", model=fake)
    assert result.model == "policy"
    assert result.intent == "income_update"
    assert "123-45-6789" not in result.reply
    assert fake.calls == []


def test_malformed_proposals_rejected_before_commit(
    conn: sqlite3.Connection,
) -> None:
    fake = FakeClaude(
        {
            "intent": "general",
            "propose_facts": "prefs.rate_type=fixed",
            "reply_draft": "ok",
        }
    )
    with pytest.raises(ValueError, match="list of objects"):
        run_turn(CASE, "fixed please", model=fake)
    assert recall(CASE).facts == []


def test_hard_field_proposal_rejected(conn: sqlite3.Connection) -> None:
    fake = FakeClaude(
        {
            "intent": "general",
            "propose_facts": [{"path": "loan.amount", "value": 999999}],
            "reply_draft": "Setting your loan amount.",
        }
    )
    result = run_turn(CASE, "set my loan amount to 999999", model=fake)
    assert result.proposes[0]["status"] == "rejected"
    assert recall(CASE, paths=["loan.amount"]).facts == []
    assert "Could not save from chat" in result.reply


def test_reply_cites_los_over_chat(conn: sqlite3.Connection) -> None:
    commit_fact(
        CASE,
        "prefs.rate_type",
        "arm",
        "soft",
        "chat",
        1,
        "turn-old",
        "chat-orchestrator",
    )
    commit_fact(
        CASE,
        "prefs.rate_type",
        "fixed",
        "soft",
        "los",
        2,
        "los-1",
        "los-sync",
    )
    fake = FakeClaude(
        {
            "intent": "general",
            "propose_facts": [],
            "reply_draft": "Your loan file shows prefs.rate_type = 'fixed'.",
        }
    )
    result = run_turn(CASE, "what rate type do I have?", model=fake)
    assert result.recall[0]["value"] == "fixed"
    assert result.recall[0]["authority"] == 2
    assert "loan file" in result.reply.lower()


def test_http_turn_and_recall_endpoints(client: TestClient, conn: sqlite3.Connection) -> None:
    set_model_factory(HeuristicModel)
    resp = client.post(
        "/v1/turns",
        json={"case_id": CASE, "message": "I want a fixed rate purchase"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "heuristic"
    assert any(p["path"] == "prefs.rate_type" for p in body["proposes"])

    recall_resp = client.get("/v1/recall", params={"case_id": CASE})
    assert recall_resp.status_code == 200
    facts = recall_resp.json()["facts"]
    paths = {f["path"] for f in facts}
    assert "prefs.rate_type" in paths


def test_default_factory_honors_persistent_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import api.main as api_main

    db_path = tmp_path / "chat.db"
    monkeypatch.setenv("CASE_MEMORY_DB", str(db_path))
    first = api_main._default_conn_factory()
    with bind_connection(first):
        commit_fact(
            "CASE-PERSIST",
            "prefs.rate_type",
            "fixed",
            "soft",
            "chat",
            1,
            "turn-persist",
            "chat-orchestrator",
        )
    first.close()

    second = api_main._default_conn_factory()
    with bind_connection(second):
        facts = recall("CASE-PERSIST", paths=["prefs.rate_type"]).facts
    second.close()
    assert facts[0].value == "fixed"


def test_parse_model_json_strips_fences() -> None:
    raw = '```json\n{"intent":"general","propose_facts":[],"reply_draft":"hi"}\n```'
    data = _parse_model_json(raw)
    assert data["intent"] == "general"
    assert data["reply_draft"] == "hi"


def test_claude_model_posts_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    class FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "content": [
                    {
                        "type": "text",
                        "text": '{"intent":"prequal","propose_facts":[{"path":"prefs.rate_type","value":"fixed"}],"reply_draft":"ok"}',
                    }
                ]
            }

    class FakeClient:
        def __init__(self, *a: Any, **k: Any) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

        def post(self, url: str, headers: dict[str, str], json: dict[str, Any]) -> FakeResp:
            calls.append({"url": url, "headers": headers, "json": json})
            return FakeResp()

    import orchestrator.model as model_mod

    monkeypatch.setattr(model_mod.httpx, "Client", FakeClient)
    claude = ClaudeModel(api_key="test-key")
    out = claude.extract(user_message="fixed please", recall_json="[]")
    assert out["intent"] == "prequal"
    assert out["propose_facts"][0]["value"] == "fixed"
    assert calls[0]["headers"]["x-api-key"] == "test-key"
    assert "messages" in calls[0]["json"]
