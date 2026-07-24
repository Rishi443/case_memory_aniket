"""case-memory FastAPI surface (§4.3) — M-3 clarify_plan, M-4 facts:propose."""

from __future__ import annotations

import sqlite3
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from clarify import UnknownIntent, clarify_plan
from db import connect, migrate
from fact_engine import FactRejected, bind_connection, commit_fact
from fact_engine.paths import resolve_field_class

app = FastAPI(title="case-memory", version="0.1.0")


def _default_conn_factory() -> sqlite3.Connection:
    conn = connect(":memory:")
    migrate(conn)
    return conn


# Tests / process wiring replace this with a shared connection factory.
_conn_factory: Callable[[], sqlite3.Connection] = _default_conn_factory


def set_connection_factory(factory: Callable[[], sqlite3.Connection]) -> None:
    global _conn_factory
    _conn_factory = factory


def get_connection() -> sqlite3.Connection:
    return _conn_factory()


class ClarifyPlanRequest(BaseModel):
    case_id: str
    intent: str


class ProposeFactRequest(BaseModel):
    case_id: str
    path: str
    value: Any
    turn_id: str = Field(..., min_length=1)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/clarify_plan")
def post_clarify_plan(body: ClarifyPlanRequest) -> dict[str, Any]:
    conn = get_connection()
    try:
        with bind_connection(conn):
            return clarify_plan(body.case_id, body.intent)
    except UnknownIntent as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/v1/facts:propose")
def post_facts_propose(body: ProposeFactRequest) -> dict[str, Any]:
    """Chat-authority write path: soft allowlist paths commit at authority 1."""
    conn = get_connection()
    try:
        field_class = resolve_field_class(body.path)
    except KeyError as exc:
        raise HTTPException(
            status_code=400, detail=f"path not on allowlist: {body.path}"
        ) from exc

    try:
        with bind_connection(conn):
            fact = commit_fact(
                body.case_id,
                body.path,
                body.value,
                field_class,
                "chat",
                1,
                body.turn_id,
                "chat-orchestrator",
            )
    except FactRejected as exc:
        # Rejection is demo material; surface as 409 with audit already written.
        raise HTTPException(
            status_code=409,
            detail={"rejected": True, "reason": exc.reason},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "committed": True,
        "fact_id": fact.fact_id,
        "case_id": fact.case_id,
        "path": fact.path,
        "value": fact.value,
        "field_class": fact.field_class,
        "source": fact.source,
        "authority": fact.authority,
        "source_ref": fact.source_ref,
    }
