"""M-1 acceptance: supersession, authority, hard-reject, as-of, forget."""

from __future__ import annotations

import itertools
import sqlite3

import pytest

from fact_engine import (
    FactRejected,
    commit_fact,
    forget,
    recall,
    using_now,
)
from fact_engine.paths import SOURCE_AUTHORITY

CASE = "CASE-TEST"
SOFT_PATH = "prefs.rate_type"
HARD_PATH = "loan.amount"

# Source to use when writing at a given authority level (fixture mimics for flexibility).
AUTH_SOURCE = {1: "chat", 2: "los", 3: "ledger"}


def _commit(
    *,
    path: str = SOFT_PATH,
    value,
    field_class: str = "soft",
    authority: int,
    source: str | None = None,
    source_ref: str = "ref",
    written_by: str = "test",
    pinned_until: str | None = None,
):
    src = source if source is not None else AUTH_SOURCE[authority]
    # Non-fixture sources require matching authority; use fixture when we need soft+high auth.
    if src != "fixture" and SOURCE_AUTHORITY.get(src) != authority:
        src = "fixture"
    return commit_fact(
        CASE,
        path,
        value,
        field_class,
        src,
        authority,
        source_ref,
        written_by,
        pinned_until=pinned_until,
    )


def _live_count(conn: sqlite3.Connection, path: str = SOFT_PATH) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM facts "
        "WHERE case_id = ? AND path = ? AND invalid_at IS NULL",
        (CASE, path),
    ).fetchone()
    return int(row["n"])


def test_supersession_single_live(conn: sqlite3.Connection) -> None:
    """Property: after any sequence of successful commits, ≤1 live fact per (case_id, path)."""
    # Enumerate all sequences of length 1..3 over authorities {1,2,3} with increasing values.
    authorities = (1, 2, 3)
    for length in range(1, 4):
        for seq in itertools.product(authorities, repeat=length):
            # Fresh DB isolation via nested connection would be heavy; reset path by forgetting.
            # Instead: use a unique path per sequence via case reset — wipe facts for CASE.
            conn.execute("DELETE FROM facts WHERE case_id = ?", (CASE,))
            conn.execute("DELETE FROM fact_audit WHERE case_id = ?", (CASE,))
            conn.commit()

            live_auth: int | None = None
            for i, auth in enumerate(seq):
                value = f"v-{length}-{'-'.join(map(str, seq))}-{i}"
                if live_auth is not None and auth < live_auth:
                    with pytest.raises(FactRejected):
                        _commit(value=value, authority=auth)
                    assert _live_count(conn) <= 1
                    continue
                _commit(value=value, authority=auth)
                live_auth = auth
                assert _live_count(conn) == 1

            assert _live_count(conn) <= 1


def test_authority_precedence(conn: sqlite3.Connection) -> None:
    """Full 3×3 matrix: who may supersede whom."""
    results: dict[tuple[int, int], str] = {}
    for live_auth, writer_auth in itertools.product((1, 2, 3), repeat=2):
        conn.execute("DELETE FROM facts WHERE case_id = ?", (CASE,))
        conn.execute("DELETE FROM fact_audit WHERE case_id = ?", (CASE,))
        conn.commit()

        _commit(value=f"live-{live_auth}", authority=live_auth)
        if writer_auth < live_auth:
            with pytest.raises(FactRejected):
                _commit(value=f"writer-{writer_auth}", authority=writer_auth)
            result = recall(CASE, paths=[SOFT_PATH])
            assert len(result.facts) == 1
            assert result.facts[0].value == f"live-{live_auth}"
            assert result.facts[0].authority == live_auth
            reject = conn.execute(
                "SELECT op FROM fact_audit WHERE case_id = ? AND op = 'reject'",
                (CASE,),
            ).fetchone()
            assert reject is not None
            results[(live_auth, writer_auth)] = "reject"
        else:
            _commit(value=f"writer-{writer_auth}", authority=writer_auth)
            result = recall(CASE, paths=[SOFT_PATH])
            assert len(result.facts) == 1
            assert result.facts[0].value == f"writer-{writer_auth}"
            assert result.facts[0].authority == writer_auth
            results[(live_auth, writer_auth)] = "supersede"

    # Sanity: 9 cells covered; lower-left triangle rejects.
    assert len(results) == 9
    assert results[(3, 1)] == "reject"
    assert results[(3, 2)] == "reject"
    assert results[(2, 1)] == "reject"
    assert results[(1, 1)] == "supersede"
    assert results[(1, 2)] == "supersede"
    assert results[(1, 3)] == "supersede"
    assert results[(2, 2)] == "supersede"
    assert results[(2, 3)] == "supersede"
    assert results[(3, 3)] == "supersede"


def test_hard_field_from_chat_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(FactRejected):
        commit_fact(
            CASE,
            HARD_PATH,
            500000,
            "hard",
            "chat",
            1,
            "turn-1",
            "chat-orchestrator",
        )
    rows = conn.execute(
        "SELECT * FROM facts WHERE case_id = ? AND path = ?",
        (CASE, HARD_PATH),
    ).fetchall()
    assert rows == []
    audit = conn.execute(
        "SELECT op, reason FROM fact_audit WHERE case_id = ? AND op = 'reject'",
        (CASE,),
    ).fetchone()
    assert audit is not None
    assert "soft" in audit["reason"]


def test_asof_recall(conn: sqlite3.Connection) -> None:
    with using_now("2026-07-01T10:00:00Z"):
        _commit(value="fixed", authority=2, source_ref="t0")
    with using_now("2026-07-02T10:00:00Z"):
        _commit(value="arm", authority=2, source_ref="t1")

    asof = recall(CASE, paths=[SOFT_PATH], at="2026-07-01T12:00:00Z")
    assert len(asof.facts) == 1
    assert asof.facts[0].value == "fixed"
    assert asof.facts[0].valid_from == "2026-07-01T10:00:00Z"

    live = recall(CASE, paths=[SOFT_PATH])
    assert live.facts[0].value == "arm"


def test_forget_tombstone(conn: sqlite3.Connection) -> None:
    _commit(value="email", authority=1, source="chat")
    forget(CASE, SOFT_PATH, actor="compliance", reason="borrower_request")

    rows = conn.execute(
        "SELECT * FROM facts WHERE case_id = ? AND path = ?",
        (CASE, SOFT_PATH),
    ).fetchall()
    assert rows == []

    tomb = conn.execute(
        "SELECT op, reason, before, after, actor FROM fact_audit "
        "WHERE case_id = ? AND op = 'forget'",
        (CASE,),
    ).fetchone()
    assert tomb is not None
    assert tomb["reason"] == "borrower_request"
    assert tomb["actor"] == "compliance"
    assert tomb["after"] is None
    assert "email" in tomb["before"]

    assert recall(CASE, paths=[SOFT_PATH]).facts == []
