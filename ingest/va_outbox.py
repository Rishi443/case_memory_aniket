"""Verified Actions outbox → case-memory ingest adapter (Contract A / M-6).

Polls the VA ledger `events` table (path via env VA_LEDGER_DB), maps rows to
§4.4 batches with source="ledger", POSTs to CASE_MEMORY_URL /v1/ingest/events,
and sets consumed_at. Soft-no-ops when the peer DB or HTTP target is absent.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

import httpx

logger = logging.getLogger("ingest.va_outbox")

DEFAULT_CASE_MEMORY_URL = "http://127.0.0.1:8100"
AUTHORITY_SOURCE = "ledger"

# Terminal VA states that become §4.4 action.* events.
_TERMINAL_TYPE = {
    "completed": "action.completed",
    "failed": "action.failed",
}

# Default (path, value) when the transition detail does not carry them.
# Paths are closed allowlist entries from fact_engine.paths.
_DEFAULT_FACT: dict[tuple[str, str], tuple[str, Any]] = {
    ("submit_document", "completed"): ("conditions.COND-INCOME.status", "received"),
    ("submit_document", "failed"): ("conditions.COND-INCOME.status", "outstanding"),
    ("initiate_rate_lock", "completed"): ("rate_lock.status", "locked"),
    ("initiate_rate_lock", "failed"): ("rate_lock.status", "unlocked"),
}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _connect_ledger(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def map_outbox_row(
    event: sqlite3.Row | dict[str, Any],
    action: sqlite3.Row | dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Map one VA events row (+ action) to a §4.4 ingest event, or None to skip."""
    body_raw = event["body"]
    body = json.loads(body_raw) if isinstance(body_raw, str) else dict(body_raw)
    to_state = body.get("to_state")
    event_type = _TERMINAL_TYPE.get(to_state)
    if event_type is None:
        return None

    detail = body.get("detail") or {}
    if not isinstance(detail, dict):
        detail = {}

    action_id = event["action_id"]
    action_type = action["action_type"] if action is not None else detail.get("action_type")
    case_id = None
    if action is not None:
        case_id = action["loan_id"]
    case_id = detail.get("case_id") or case_id
    if not case_id:
        logger.warning("skip event id=%s: no case_id/loan_id", event["id"])
        return None

    path = detail.get("path")
    value = detail.get("value")
    if path is None or value is None:
        key = (str(action_type or ""), str(to_state))
        default = _DEFAULT_FACT.get(key)
        if default is None:
            logger.warning(
                "skip event id=%s: no path/value for action_type=%r to_state=%r",
                event["id"],
                action_type,
                to_state,
            )
            return None
        path, value = default

    return {
        "event_id": str(event["id"]),
        "type": event_type,
        "case_id": case_id,
        "body": {
            "path": path,
            "value": value,
            "authority_source": AUTHORITY_SOURCE,
            "field_class": detail.get("field_class", "hard"),
            "action_id": action_id,
        },
        "at": event["at"],
    }


def fetch_unconsumed(
    conn: sqlite3.Connection,
) -> list[tuple[sqlite3.Row, sqlite3.Row | None]]:
    rows = conn.execute(
        """
        SELECT e.id AS id, e.action_id AS action_id, e.event_type AS event_type,
               e.body AS body, e.at AS at, e.consumed_at AS consumed_at,
               a.loan_id AS loan_id, a.action_type AS action_type, a.payload AS payload
        FROM events e
        LEFT JOIN actions a ON a.action_id = e.action_id
        WHERE e.consumed_at IS NULL
        ORDER BY e.id ASC
        """
    ).fetchall()
    out: list[tuple[sqlite3.Row, sqlite3.Row | None]] = []
    for row in rows:
        action = None
        if row["loan_id"] is not None:
            action = row  # joined columns available on the same row
        out.append((row, action))
    return out


def mark_consumed(conn: sqlite3.Connection, event_ids: list[int], at: str | None = None) -> None:
    if not event_ids:
        return
    stamp = at or _now()
    conn.executemany(
        "UPDATE events SET consumed_at = ? WHERE id = ?",
        [(stamp, eid) for eid in event_ids],
    )
    conn.commit()


def post_ingest_batch(
    events: list[dict[str, Any]],
    *,
    base_url: str | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """POST §4.4 batch to case-memory. Raises httpx errors on failure."""
    url = (base_url or os.environ.get("CASE_MEMORY_URL", DEFAULT_CASE_MEMORY_URL)).rstrip(
        "/"
    )
    payload = {"source": "ledger", "events": events}
    with httpx.Client(timeout=timeout_s) as client:
        resp = client.post(f"{url}/v1/ingest/events", json=payload)
        resp.raise_for_status()
        return resp.json()


def poll_once(
    *,
    ledger_db: str | None = None,
    case_memory_url: str | None = None,
) -> dict[str, Any]:
    """One poll cycle: map unconsumed events, POST batch, mark consumed.

    Soft-no-op when VA_LEDGER_DB is unset/missing or case-memory is unreachable.
    """
    db_path = ledger_db or os.environ.get("VA_LEDGER_DB")
    if not db_path:
        logger.info("VA_LEDGER_DB unset — va_outbox no-op")
        return {"status": "skipped", "reason": "no_va_ledger_db", "posted": 0, "consumed": 0}
    if not os.path.exists(db_path):
        logger.info("VA_LEDGER_DB path missing (%s) — va_outbox no-op", db_path)
        return {"status": "skipped", "reason": "missing_db", "posted": 0, "consumed": 0}

    conn = _connect_ledger(db_path)
    try:
        pairs = fetch_unconsumed(conn)
        if not pairs:
            return {"status": "ok", "posted": 0, "consumed": 0, "skipped": 0}

        to_post: list[dict[str, Any]] = []
        consume_ids: list[int] = []
        skipped = 0
        for event, action in pairs:
            mapped = map_outbox_row(event, action)
            consume_ids.append(int(event["id"]))
            if mapped is None:
                skipped += 1
                continue
            to_post.append(mapped)

        if to_post:
            try:
                post_ingest_batch(to_post, base_url=case_memory_url)
            except (httpx.HTTPError, OSError) as exc:
                logger.info("case-memory ingest unreachable — leaving events unconsumed: %s", exc)
                return {
                    "status": "soft_fail",
                    "reason": str(exc),
                    "posted": 0,
                    "consumed": 0,
                    "pending": len(pairs),
                }

        mark_consumed(conn, consume_ids)
        return {
            "status": "ok",
            "posted": len(to_post),
            "consumed": len(consume_ids),
            "skipped": skipped,
        }
    finally:
        conn.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    result = poll_once()
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
