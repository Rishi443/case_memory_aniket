"""M-3 / M-4: clarify ladder, propose path, PII redaction."""

from __future__ import annotations

import sqlite3
from typing import Any, Callable

import pytest
from fastapi.testclient import TestClient

from api.main import app, set_connection_factory
from fact_engine import FactRejected, commit_fact, recall

CASE = "CASE-CLARIFY"


@pytest.fixture()
def client(conn: sqlite3.Connection):
    set_connection_factory(lambda: conn)
    with TestClient(app) as c:
        yield c
    # Restore a safe default so other tests don't share this conn unexpectedly.
    set_connection_factory(_fresh_memory)


def _fresh_memory() -> sqlite3.Connection:
    from db import connect, migrate

    c = connect(":memory:")
    migrate(c)
    return c


def _seed(
    path: str,
    value: Any,
    *,
    field_class: str,
    source: str,
    authority: int,
    source_ref: str = "seed",
) -> None:
    commit_fact(
        CASE,
        path,
        value,
        field_class,
        source,
        authority,
        source_ref,
        "test-seed",
    )


# ---------------------------------------------------------------------------
# §6 fact-vs-clarify ladder — table-driven over all five rungs
# ---------------------------------------------------------------------------


def _rung1_setup() -> None:
    """Case/SoR values exist → use them, cite as file truth."""
    _seed("loan.purpose", "purchase", field_class="soft", source="los", authority=2)
    _seed(
        "property.address_id",
        "ADDR-100",
        field_class="link",
        source="los",
        authority=2,
    )
    _seed("prefs.rate_type", "fixed", field_class="soft", source="los", authority=2)


def _rung1_assert(client: TestClient, conn: sqlite3.Connection) -> None:
    resp = client.post(
        "/v1/clarify_plan", json={"case_id": CASE, "intent": "prequal"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is True
    assert body["missing_slots"] == []
    assert set(body["resolved"]) == {
        "loan.purpose",
        "property.address_id",
        "prefs.rate_type",
    }
    for path, item in body["resolved"].items():
        assert item["source"] == "los"
        assert item["authority"] == 2
        assert "value" in item


def _rung2_setup() -> None:
    """Durable chat facts exist → use them, cite source class."""
    _seed(
        "loan.purpose", "refinance", field_class="soft", source="chat", authority=1
    )
    _seed(
        "property.address_id",
        "ADDR-CHAT",
        field_class="link",
        source="tool",
        authority=2,
    )
    _seed(
        "prefs.rate_type", "arm", field_class="soft", source="chat", authority=1
    )


def _rung2_assert(client: TestClient, conn: sqlite3.Connection) -> None:
    resp = client.post(
        "/v1/clarify_plan", json={"case_id": CASE, "intent": "prequal"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is True
    assert body["resolved"]["loan.purpose"]["source"] == "chat"
    assert body["resolved"]["prefs.rate_type"]["source"] == "chat"
    assert body["resolved"]["property.address_id"]["source"] == "tool"


def _rung3_setup() -> None:
    """Live link fact present — new entity must disambiguate via tool, not chat."""
    _seed(
        "property.address_id",
        "ADDR-OLD",
        field_class="link",
        source="tool",
        authority=2,
    )
    _seed("loan.purpose", "purchase", field_class="soft", source="chat", authority=1)
    _seed("prefs.rate_type", "fixed", field_class="soft", source="chat", authority=1)


def _rung3_assert(client: TestClient, conn: sqlite3.Connection) -> None:
    plan = client.post(
        "/v1/clarify_plan", json={"case_id": CASE, "intent": "prequal"}
    ).json()
    assert plan["ready"] is True
    assert plan["resolved"]["property.address_id"]["value"] == "ADDR-OLD"

    # Chat cannot supersede / write link fields — disambiguation is tool-only.
    reject = client.post(
        "/v1/facts:propose",
        json={
            "case_id": CASE,
            "path": "property.address_id",
            "value": "ADDR-NEW",
            "turn_id": "turn-disambig",
        },
    )
    assert reject.status_code == 409
    assert reject.json()["detail"]["rejected"] is True

    audit = conn.execute(
        "SELECT op, reason FROM fact_audit WHERE case_id = ? AND op = 'reject' "
        "ORDER BY id DESC LIMIT 1",
        (CASE,),
    ).fetchone()
    assert audit is not None
    assert "soft" in audit["reason"]

    # Confirmation via disambiguation tool (authority 2) supersedes the link.
    commit_fact(
        CASE,
        "property.address_id",
        "ADDR-NEW",
        "link",
        "tool",
        2,
        "disambiguation-tool",
        "disambiguation-tool",
    )
    recalled = recall(CASE, paths=["property.address_id"])
    assert recalled.facts[0].value == "ADDR-NEW"
    assert recalled.facts[0].authority == 2


def _rung4_setup() -> None:
    """Required slots missing → checklist clarify (one consolidated missing list)."""
    _seed("loan.purpose", "purchase", field_class="soft", source="chat", authority=1)
    # property.address_id and prefs.rate_type absent


def _rung4_assert(client: TestClient, conn: sqlite3.Connection) -> None:
    resp = client.post(
        "/v1/clarify_plan", json={"case_id": CASE, "intent": "prequal"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is False
    missing_paths = [s["path"] for s in body["missing_slots"]]
    assert missing_paths == ["property.address_id", "prefs.rate_type"]
    for slot in body["missing_slots"]:
        assert slot["prompt_hint"]
        assert slot["prompt_hint"] != "secure_capture"
    assert "loan.purpose" in body["resolved"]


def _rung5_setup() -> None:
    """SSN/income/credit → never guess, never free-collect; secure-capture route."""
    pass


def _rung5_assert(client: TestClient, conn: sqlite3.Connection) -> None:
    resp = client.post(
        "/v1/clarify_plan", json={"case_id": CASE, "intent": "income_update"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is False
    assert body["resolved"] == {}
    assert len(body["missing_slots"]) == 1
    slot = body["missing_slots"][0]
    assert slot["path"] == "income"
    assert slot["prompt_hint"] == "secure_capture"
    # Never treat as chat-collectable checklist copy.
    assert "provide" not in slot["prompt_hint"].lower()


RUNG_CASES: list[tuple[int, Callable[[], None], Callable[..., None]]] = [
    (1, _rung1_setup, _rung1_assert),
    (2, _rung2_setup, _rung2_assert),
    (3, _rung3_setup, _rung3_assert),
    (4, _rung4_setup, _rung4_assert),
    (5, _rung5_setup, _rung5_assert),
]


@pytest.mark.parametrize(
    "rung,setup,assert_fn",
    RUNG_CASES,
    ids=[f"rung-{r}" for r, _, _ in RUNG_CASES],
)
def test_clarify_ladder(
    client: TestClient,
    conn: sqlite3.Connection,
    rung: int,
    setup: Callable[[], None],
    assert_fn: Callable[..., None],
) -> None:
    del rung  # identity for parametrize ids
    conn.execute("DELETE FROM facts WHERE case_id = ?", (CASE,))
    conn.execute("DELETE FROM fact_audit WHERE case_id = ?", (CASE,))
    conn.commit()
    setup()
    assert_fn(client, conn)


# ---------------------------------------------------------------------------
# M-4: PII redaction cases + hard-field rejection through HTTP
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,reason_substr",
    [
        ("SSN 123-45-6789", "SSN"),
        ("my social security number is on file", "credit/SSN"),
        ("credit score 720", "credit"),
        ("annual income 150000", "income"),
        ("salary details follow", "income"),
        (["open", "fico is 680"], "credit"),
    ],
)
def test_pii_redaction_rejected(
    conn: sqlite3.Connection, value: Any, reason_substr: str
) -> None:
    with pytest.raises(FactRejected) as excinfo:
        commit_fact(
            CASE,
            "open_questions",
            value if isinstance(value, list) else [value],
            "soft",
            "chat",
            1,
            "turn-pii",
            "chat-orchestrator",
        )
    assert reason_substr.lower() in excinfo.value.reason.lower() or reason_substr in excinfo.value.reason

    rows = conn.execute(
        "SELECT * FROM facts WHERE case_id = ? AND path = ?",
        (CASE, "open_questions"),
    ).fetchall()
    assert rows == []

    audit = conn.execute(
        "SELECT op, reason, after FROM fact_audit WHERE case_id = ? AND op = 'reject' "
        "ORDER BY id DESC LIMIT 1",
        (CASE,),
    ).fetchone()
    assert audit is not None
    assert "PII" in audit["reason"]
    assert "[REDACTED]" in audit["after"]
    assert "123-45-6789" not in audit["after"]
    assert "111-22-3333" not in audit["after"]


def test_pii_clean_value_commits(conn: sqlite3.Connection) -> None:
    fact = commit_fact(
        CASE,
        "prefs.contact_channel",
        "email",
        "soft",
        "chat",
        1,
        "turn-clean",
        "chat-orchestrator",
    )
    assert fact.value == "email"
    assert recall(CASE, paths=["prefs.contact_channel"]).facts[0].value == "email"


def test_hard_field_rejected_via_http(client: TestClient, conn: sqlite3.Connection) -> None:
    resp = client.post(
        "/v1/facts:propose",
        json={
            "case_id": CASE,
            "path": "loan.amount",
            "value": 500000,
            "turn_id": "turn-hard",
        },
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["rejected"] is True
    assert "soft" in detail["reason"]

    rows = conn.execute(
        "SELECT * FROM facts WHERE case_id = ? AND path = ?",
        (CASE, "loan.amount"),
    ).fetchall()
    assert rows == []

    audit = conn.execute(
        "SELECT op, reason FROM fact_audit WHERE case_id = ? AND op = 'reject'",
        (CASE,),
    ).fetchone()
    assert audit is not None


def test_soft_propose_commits_via_http(client: TestClient, conn: sqlite3.Connection) -> None:
    resp = client.post(
        "/v1/facts:propose",
        json={
            "case_id": CASE,
            "path": "prefs.rate_type",
            "value": "fixed",
            "turn_id": "turn-soft",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["committed"] is True
    assert body["authority"] == 1
    assert body["source"] == "chat"
    assert body["value"] == "fixed"


def test_pii_rejected_via_http(client: TestClient, conn: sqlite3.Connection) -> None:
    resp = client.post(
        "/v1/facts:propose",
        json={
            "case_id": CASE,
            "path": "open_questions",
            "value": ["borrower said SSN is 111-22-3333"],
            "turn_id": "turn-http-pii",
        },
    )
    assert resp.status_code == 409
    assert "PII" in resp.json()["detail"]["reason"]
    # Response must not echo the SSN.
    assert "111-22-3333" not in resp.text
    assert conn.execute(
        "SELECT COUNT(*) AS n FROM facts WHERE path = 'open_questions'"
    ).fetchone()["n"] == 0
