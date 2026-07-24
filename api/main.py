"""case-memory FastAPI app — ingest routes (M-2)."""

from __future__ import annotations

import os
import sqlite3
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from db.connection import migrate
from fact_engine import bind_connection
from ingest.service import process_batch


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


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create_app(db_path: str | None = None) -> FastAPI:
    path = db_path if db_path is not None else os.environ.get("CASE_MEMORY_DB", ":memory:")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        conn = _connect(path)
        migrate(conn)
        app.state.db = conn
        try:
            yield
        finally:
            conn.close()

    app = FastAPI(title="case-memory", version="0.1.0", lifespan=lifespan)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/ingest/events", response_model=IngestBatchResponse)
    def ingest_events(body: IngestBatchRequest, request: Request) -> IngestBatchResponse:
        conn: sqlite3.Connection = request.app.state.db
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

    return app


app = create_app()
