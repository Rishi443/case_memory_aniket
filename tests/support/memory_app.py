"""Test-only case-memory ASGI app: ingest + recall for M-6 e2e.

Production routes land in M-2/M-5; this harness lets Contract A/B tests run
against fact_engine without waiting on those packets' HTTP surface.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Query, Request
from pydantic import BaseModel, Field

from fact_engine import FactRejected, bind_connection, commit_fact, recall

AUTHORITY = {"ledger": 3, "los": 2, "tool": 2, "chat": 1, "fixture": 2}


class IngestEvent(BaseModel):
    event_id: str
    type: str
    case_id: str
    body: dict[str, Any]
    at: str


class IngestBatch(BaseModel):
    source: str
    events: list[IngestEvent] = Field(default_factory=list)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def create_memory_app(conn: sqlite3.Connection) -> FastAPI:
    app = FastAPI(title="case-memory-m6-harness")
    app.state.db = conn

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/ingest/events")
    def ingest_events(batch: IngestBatch, request: Request) -> dict[str, Any]:
        db: sqlite3.Connection = request.app.state.db
        results: list[dict[str, Any]] = []
        with bind_connection(db):
            for ev in batch.events:
                existing = db.execute(
                    "SELECT 1 FROM consumed_events WHERE source = ? AND event_id = ?",
                    (batch.source, ev.event_id),
                ).fetchone()
                if existing:
                    results.append({"event_id": ev.event_id, "status": "duplicate"})
                    continue

                path = ev.body.get("path")
                value = ev.body.get("value")
                if path is None or "value" not in ev.body:
                    results.append(
                        {"event_id": ev.event_id, "status": "rejected", "reason": "missing path/value"}
                    )
                    continue

                authority_source = ev.body.get("authority_source", batch.source)
                if authority_source == "fixture":
                    authority = int(ev.body.get("authority", 2))
                else:
                    authority = AUTHORITY.get(authority_source, AUTHORITY.get(batch.source, 2))
                field_class = ev.body.get("field_class", "hard")
                # Ledger facts cite the VA action_id when present (M-6 acceptance).
                source_ref = (
                    ev.body.get("action_id")
                    or ev.body.get("source_ref")
                    or ev.event_id
                )
                source = batch.source if batch.source in AUTHORITY or batch.source == "fixture" else authority_source
                if source not in {"ledger", "los", "chat", "tool", "fixture"}:
                    source = "ledger" if authority_source == "ledger" else "los"

                try:
                    commit_fact(
                        case_id=ev.case_id,
                        path=path,
                        value=value,
                        field_class=field_class,
                        source=source,
                        authority=authority,
                        source_ref=str(source_ref),
                        written_by=(
                            "ingest.va_outbox"
                            if source == "ledger"
                            else f"ingest.{batch.source}"
                        ),
                        pinned_until=ev.body.get("pinned_until"),
                    )
                    db.execute(
                        "INSERT INTO consumed_events(source, event_id, at) VALUES (?, ?, ?)",
                        (batch.source, ev.event_id, _now()),
                    )
                    db.commit()
                    results.append({"event_id": ev.event_id, "status": "committed"})
                except (FactRejected, ValueError, KeyError) as exc:
                    # Consume poison events so the outbox does not tight-loop.
                    try:
                        db.execute(
                            "INSERT INTO consumed_events(source, event_id, at) VALUES (?, ?, ?)",
                            (batch.source, ev.event_id, _now()),
                        )
                        db.commit()
                    except sqlite3.IntegrityError:
                        db.rollback()
                    results.append(
                        {
                            "event_id": ev.event_id,
                            "status": "rejected",
                            "reason": str(exc),
                        }
                    )
        return {"results": results}

    @app.get("/v1/recall")
    def recall_endpoint(
        request: Request,
        case_id: str = Query(...),
        paths: str | None = Query(None),
        at: str | None = Query(None),
    ) -> dict[str, Any]:
        db: sqlite3.Connection = request.app.state.db
        path_list = [p for p in (paths or "").split(",") if p] or None
        with bind_connection(db):
            result = recall(case_id=case_id, paths=path_list, at=at)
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

    @app.post("/v1/clarify_plan")
    def clarify_plan(payload: dict[str, Any]) -> dict[str, Any]:
        # Minimal stub until M-3; always ready with empty missing.
        return {
            "ready": True,
            "missing_slots": [],
            "resolved": {},
            "case_id": payload.get("case_id"),
            "intent": payload.get("intent"),
        }

    return app
