"""Ingest batch processor: dedupe via consumed_events + commit_fact (§4.3/§4.4)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from fact_engine import FactRejected, commit_fact, using_now
from fact_engine.paths import SOURCE_AUTHORITY, VALID_SOURCES
from ingest.mapping import EVENT_TYPE_MAP

ResultStatus = str  # committed | duplicate | rejected


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _already_consumed(conn: sqlite3.Connection, source: str, event_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM consumed_events WHERE source = ? AND event_id = ?",
        (source, event_id),
    ).fetchone()
    return row is not None


def _resolve_path(event_type: str, body: dict[str, Any]) -> str:
    mapping = EVENT_TYPE_MAP[event_type]
    body_path = body.get("path")
    if mapping.path is not None:
        if body_path is not None and body_path != mapping.path:
            raise ValueError(
                f"body.path {body_path!r} conflicts with mapping path {mapping.path!r} "
                f"for type {event_type}"
            )
        return mapping.path
    if not isinstance(body_path, str) or not body_path:
        raise ValueError(f"body.path required for event type {event_type}")
    return body_path


def _resolve_fact_source_and_authority(
    batch_source: str, event_type: str, body: dict[str, Any]
) -> tuple[str, int]:
    """Map batch source + mapping authority onto commit_fact (source, authority)."""
    mapping = EVENT_TYPE_MAP[event_type]
    if batch_source == "fixture":
        # Fixture mimics authority_source when present; else mapping default.
        mimicked = body.get("authority_source")
        if mimicked is not None:
            if mimicked not in SOURCE_AUTHORITY:
                raise ValueError(f"unknown authority_source: {mimicked}")
            return "fixture", SOURCE_AUTHORITY[mimicked]
        return "fixture", mapping.authority
    if batch_source not in VALID_SOURCES:
        raise ValueError(f"invalid source: {batch_source}")
    # Non-fixture: mapping authority must match the batch source's rank.
    expected = SOURCE_AUTHORITY[batch_source]
    if mapping.authority != expected:
        raise ValueError(
            f"event type {event_type} maps to authority {mapping.authority}, "
            f"incompatible with source {batch_source} (expected {expected})"
        )
    return batch_source, mapping.authority


def _pinned_until(path: str, body: dict[str, Any]) -> str | None:
    if body.get("pinned"):
        return body.get("pinned_until") or "9999-12-31T23:59:59Z"
    if path.startswith("rate_lock."):
        # rate_lock.* is pinned per §3 / §8 pinned_survives.
        return body.get("pinned_until") or "9999-12-31T23:59:59Z"
    return None


def process_event(
    conn: sqlite3.Connection,
    source: str,
    event: dict[str, Any],
    *,
    written_by: str = "ingest/events",
) -> dict[str, str]:
    """Process one event. Returns {event_id, status} with status in committed|duplicate|rejected."""
    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        return {"event_id": str(event_id or ""), "status": "rejected", "reason": "missing event_id"}

    if _already_consumed(conn, source, event_id):
        return {"event_id": event_id, "status": "duplicate"}

    event_type = event.get("type")
    case_id = event.get("case_id")
    body = event.get("body") or {}
    at = event.get("at") or _utc_now()

    if event_type not in EVENT_TYPE_MAP:
        return {
            "event_id": event_id,
            "status": "rejected",
            "reason": f"unknown event type: {event_type}",
        }
    if not isinstance(case_id, str) or not case_id:
        return {"event_id": event_id, "status": "rejected", "reason": "missing case_id"}
    if not isinstance(body, dict):
        return {"event_id": event_id, "status": "rejected", "reason": "body must be object"}
    if "value" not in body:
        return {"event_id": event_id, "status": "rejected", "reason": "body.value required"}

    mapping = EVENT_TYPE_MAP[event_type]
    try:
        path = _resolve_path(event_type, body)
        fact_source, authority = _resolve_fact_source_and_authority(source, event_type, body)
        pinned = _pinned_until(path, body)

        # Dedupe row + commit_fact share one transaction: insert first, then
        # commit_fact()'s conn.commit() finalizes both (or FactRejected path).
        conn.execute(
            "INSERT INTO consumed_events(source, event_id, at) VALUES (?, ?, ?)",
            (source, event_id, at if isinstance(at, str) else _utc_now()),
        )
        with using_now(at if isinstance(at, str) else _utc_now()):
            commit_fact(
                case_id,
                path,
                body["value"],
                mapping.field_class,
                fact_source,
                authority,
                event_id,
                written_by=written_by,
                pinned_until=pinned,
            )
        return {"event_id": event_id, "status": "committed"}
    except FactRejected as exc:
        # commit_fact already committed the reject audit (+ our consumed_events row).
        return {"event_id": event_id, "status": "rejected", "reason": exc.reason}
    except Exception as exc:
        conn.rollback()
        return {"event_id": event_id, "status": "rejected", "reason": str(exc)}


def process_batch(
    conn: sqlite3.Connection,
    source: str,
    events: list[dict[str, Any]],
    *,
    written_by: str = "ingest/events",
) -> list[dict[str, str]]:
    if source not in VALID_SOURCES:
        raise ValueError(f"invalid source: {source}")
    return [process_event(conn, source, ev, written_by=written_by) for ev in events]
