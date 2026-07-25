"""case-memory FastAPI surface (§4.3) + orchestrator turn loop + ask UI."""

from __future__ import annotations

import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from clarify import UnknownIntent, clarify_plan
from db import connect, migrate
from fact_engine import FactRejected, bind_connection, case_timeline, commit_fact, recall
from fact_engine.paths import resolve_field_class
from graph.client import GraphClient, get_graph_client
from ingest.service import process_batch
from orchestrator import run_turn
from orchestrator.model import ModelClient, get_default_model

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def _default_conn_factory() -> sqlite3.Connection:
    conn = connect(os.environ.get("CASE_MEMORY_DB", ":memory:"))
    migrate(conn)
    return conn


# Tests / process wiring replace this with a shared connection factory.
_conn_factory: Callable[[], sqlite3.Connection] = _default_conn_factory
_model_factory: Callable[[], ModelClient] = get_default_model
_graph_factory: Callable[[], GraphClient] = get_graph_client


def set_connection_factory(factory: Callable[[], sqlite3.Connection]) -> None:
    global _conn_factory
    _conn_factory = factory


def set_model_factory(factory: Callable[[], ModelClient]) -> None:
    global _model_factory
    _model_factory = factory


def set_graph_factory(factory: Callable[[], GraphClient]) -> None:
    global _graph_factory
    _graph_factory = factory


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


class IngestEvent(BaseModel):
    event_id: str
    type: str
    case_id: str
    body: dict[str, Any] = Field(default_factory=dict)
    at: str | None = None


class IngestBatchRequest(BaseModel):
    source: str
    events: list[IngestEvent]


class IngestEventResult(BaseModel):
    event_id: str
    status: str  # committed | duplicate | rejected
    reason: str | None = None


class IngestBatchResponse(BaseModel):
    results: list[IngestEventResult]


class TurnRequest(BaseModel):
    case_id: str
    message: str = Field(..., min_length=1)
    intent: str | None = None
    turn_id: str | None = None


class WikiEnrichRequest(BaseModel):
    case_id: str
    title: str = "Mortgage"


def _register_routes(app: FastAPI) -> None:
    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/recall")
    def get_recall(
        case_id: str,
        request: Request,
        paths: str | None = None,
        at: str | None = None,
    ) -> dict[str, Any]:
        conn: sqlite3.Connection = getattr(request.app.state, "db", None) or get_connection()
        path_list = [p for p in (paths or "").split(",") if p] or None
        with bind_connection(conn):
            result = recall(case_id, paths=path_list, at=at)
        return {
            "case_id": result.case_id,
            "at": result.at,
            "facts": [
                {
                    "path": f.path,
                    "value": f.value,
                    "source": f.source,
                    "authority": f.authority,
                    "source_ref": f.source_ref,
                    "valid_from": f.valid_from,
                    "pinned_until": f.pinned_until,
                }
                for f in result.facts
            ],
        }

    @app.post("/v1/turns")
    def post_turn(body: TurnRequest, request: Request) -> dict[str, Any]:
        """Chat turn: recall → journey → model → clarify → propose → reply + trace."""
        conn: sqlite3.Connection = getattr(request.app.state, "db", None) or get_connection()
        model = _model_factory()
        graph = _graph_factory()
        try:
            with bind_connection(conn):
                result = run_turn(
                    body.case_id,
                    body.message,
                    intent=body.intent,
                    model=model,
                    turn_id=body.turn_id,
                    graph=graph,
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.to_dict()

    @app.post("/v1/enrich/wikipedia")
    def enrich_wikipedia(body: WikiEnrichRequest) -> dict[str, Any]:
        """Attach educational context to the graph without writing loan facts."""
        from ingest.wikipedia import attach_wikipedia_explainer

        return attach_wikipedia_explainer(
            body.case_id, body.title, graph=_graph_factory()
        )

    @app.post("/v1/ingest/events", response_model=IngestBatchResponse)
    def ingest_events(body: IngestBatchRequest, request: Request) -> IngestBatchResponse:
        conn: sqlite3.Connection = getattr(request.app.state, "db", None) or get_connection()
        try:
            with bind_connection(conn):
                raw = process_batch(
                    conn,
                    body.source,
                    [e.model_dump() for e in body.events],
                    written_by="api/ingest",
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return IngestBatchResponse(results=[IngestEventResult(**r) for r in raw])

    @app.get("/v1/cases/{case_id}/timeline")
    def get_case_timeline(case_id: str, request: Request) -> dict[str, Any]:
        conn: sqlite3.Connection = getattr(request.app.state, "db", None) or get_connection()
        with bind_connection(conn):
            return case_timeline(case_id)

    @app.get("/demo", response_class=HTMLResponse)
    def demo_ui() -> str:
        return (UI_DIR / "timeline.html").read_text(encoding="utf-8")

    @app.get("/ask", response_class=HTMLResponse)
    def ask_ui() -> str:
        return (UI_DIR / "ask.html").read_text(encoding="utf-8")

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


def create_app(db_path: str | None = None) -> FastAPI:
    """App bound to a DB path (M-2 tests / demo). Sets connection factory for the lifespan."""
    path = db_path if db_path is not None else os.environ.get("CASE_MEMORY_DB", ":memory:")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        conn = connect(path)
        migrate(conn)
        application.state.db = conn
        prev = _conn_factory
        set_connection_factory(lambda c=conn: c)
        try:
            yield
        finally:
            set_connection_factory(prev)
            conn.close()

    application = FastAPI(title="case-memory", version="0.1.0", lifespan=lifespan)
    _register_routes(application)
    return application


app = FastAPI(title="case-memory", version="0.1.0")
_register_routes(app)
