"""Fact engine — sole writer to `facts` (§4.2)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator

from fact_engine.paths import (
    SOURCE_AUTHORITY,
    VALID_FIELD_CLASSES,
    VALID_SOURCES,
    validate_path_value,
)
from fact_engine.pii import redact_chat_value
from fact_engine.types import Fact, FactRejected, RecallItem, RecallResult

_CONN: ContextVar[sqlite3.Connection | None] = ContextVar("fact_engine_conn", default=None)

# Frozen commit_fact has no valid_from; tests/demo pin wall-clock via using_now.
_NOW_OVERRIDE: str | None = None


@contextmanager
def bind_connection(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    token = _CONN.set(conn)
    try:
        yield conn
    finally:
        _CONN.reset(token)


def set_now(iso: str | None) -> None:
    global _NOW_OVERRIDE
    _NOW_OVERRIDE = iso


@contextmanager
def using_now(iso: str) -> Iterator[None]:
    prev = _NOW_OVERRIDE
    set_now(iso)
    try:
        yield
    finally:
        set_now(prev)


def _conn() -> sqlite3.Connection:
    conn = _CONN.get()
    if conn is None:
        raise RuntimeError("fact_engine connection not bound; use bind_connection(conn)")
    return conn


def _now() -> str:
    if _NOW_OVERRIDE is not None:
        return _NOW_OVERRIDE
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _new_fact_id() -> str:
    return str(uuid.uuid4())


def _row_to_fact(row: sqlite3.Row) -> Fact:
    return Fact(
        fact_id=row["fact_id"],
        case_id=row["case_id"],
        path=row["path"],
        value=json.loads(row["value"]),
        field_class=row["field_class"],
        source=row["source"],
        authority=row["authority"],
        source_ref=row["source_ref"],
        written_by=row["written_by"],
        valid_from=row["valid_from"],
        invalid_at=row["invalid_at"],
        pinned_until=row["pinned_until"],
    )


def _fact_payload(fact: Fact) -> dict[str, Any]:
    return {
        "fact_id": fact.fact_id,
        "case_id": fact.case_id,
        "path": fact.path,
        "value": fact.value,
        "field_class": fact.field_class,
        "source": fact.source,
        "authority": fact.authority,
        "source_ref": fact.source_ref,
        "written_by": fact.written_by,
        "valid_from": fact.valid_from,
        "invalid_at": fact.invalid_at,
        "pinned_until": fact.pinned_until,
    }


def _fact_json(fact: Fact | None) -> str | None:
    if fact is None:
        return None
    return json.dumps(_fact_payload(fact), sort_keys=True)


def _live_fact(conn: sqlite3.Connection, case_id: str, path: str) -> Fact | None:
    row = conn.execute(
        "SELECT * FROM facts WHERE case_id = ? AND path = ? AND invalid_at IS NULL",
        (case_id, path),
    ).fetchone()
    return _row_to_fact(row) if row else None


def _write_audit(
    conn: sqlite3.Connection,
    *,
    fact_id: str | None,
    case_id: str,
    op: str,
    reason: str | None,
    before: str | None,
    after: str | None,
    actor: str,
    at: str,
) -> None:
    conn.execute(
        "INSERT INTO fact_audit(fact_id, case_id, op, reason, before, after, actor, at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (fact_id, case_id, op, reason, before, after, actor, at),
    )


def commit_fact(
    case_id: str,
    path: str,
    value: Any,
    field_class: str,
    source: str,
    authority: int,
    source_ref: str,
    written_by: str,
    pinned_until: str | None = None,
) -> Fact:
    """ONE txn: validate → authority → supersede live → insert → audit."""
    conn = _conn()
    at = _now()

    if source not in VALID_SOURCES:
        raise ValueError(f"invalid source: {source}")
    if field_class not in VALID_FIELD_CLASSES:
        raise ValueError(f"invalid field_class: {field_class}")
    if not isinstance(authority, int) or authority < 1 or authority > 3:
        raise ValueError(f"invalid authority: {authority}")

    validate_path_value(path, value, field_class)

    if source != "fixture":
        expected = SOURCE_AUTHORITY[source]
        if authority != expected:
            raise ValueError(
                f"authority {authority} does not match source {source} (expected {expected})"
            )

    # Chat may only commit soft fields.
    if source == "chat" and field_class != "soft":
        reason = "chat may only commit field_class=soft"
        before = _fact_json(_live_fact(conn, case_id, path))
        _write_audit(
            conn,
            fact_id=None,
            case_id=case_id,
            op="reject",
            reason=reason,
            before=before,
            after=json.dumps({"path": path, "value": value, "source": source}),
            actor=written_by,
            at=at,
        )
        conn.commit()
        raise FactRejected(reason)

    # PII redaction hook BEFORE insert (§7): reject SSN/income/credit patterns.
    if source == "chat":
        try:
            value = redact_chat_value(path, value)
        except FactRejected as exc:
            before = _fact_json(_live_fact(conn, case_id, path))
            _write_audit(
                conn,
                fact_id=None,
                case_id=case_id,
                op="reject",
                reason=exc.reason,
                before=before,
                after=json.dumps(
                    {"path": path, "value": "[REDACTED]", "source": source}
                ),
                actor=written_by,
                at=at,
            )
            conn.commit()
            raise

    live = _live_fact(conn, case_id, path)
    if live is not None and authority < live.authority:
        reason = (
            f"authority {authority} cannot supersede live authority {live.authority} "
            f"on {case_id}/{path}"
        )
        _write_audit(
            conn,
            fact_id=live.fact_id,
            case_id=case_id,
            op="reject",
            reason=reason,
            before=_fact_json(live),
            after=json.dumps(
                {"path": path, "value": value, "authority": authority, "source": source}
            ),
            actor=written_by,
            at=at,
        )
        conn.commit()
        raise FactRejected(reason)

    try:
        if live is not None:
            conn.execute(
                "UPDATE facts SET invalid_at = ? WHERE fact_id = ?",
                (at, live.fact_id),
            )

        fact_id = _new_fact_id()
        conn.execute(
            "INSERT INTO facts("
            "fact_id, case_id, path, value, field_class, source, authority, "
            "source_ref, written_by, valid_from, invalid_at, pinned_until"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)",
            (
                fact_id,
                case_id,
                path,
                json.dumps(value),
                field_class,
                source,
                authority,
                source_ref,
                written_by,
                at,
                pinned_until,
            ),
        )

        fact = Fact(
            fact_id=fact_id,
            case_id=case_id,
            path=path,
            value=value,
            field_class=field_class,
            source=source,
            authority=authority,
            source_ref=source_ref,
            written_by=written_by,
            valid_from=at,
            invalid_at=None,
            pinned_until=pinned_until,
        )
        op = "supersede" if live is not None else "commit"
        _write_audit(
            conn,
            fact_id=fact_id,
            case_id=case_id,
            op=op,
            reason=None,
            before=_fact_json(live),
            after=_fact_json(fact),
            actor=written_by,
            at=at,
        )
        conn.commit()
        return fact
    except Exception:
        conn.rollback()
        raise


def recall(
    case_id: str,
    paths: list[str] | None = None,
    at: str | None = None,
) -> RecallResult:
    """Resolve by authority then recency; pinned always included."""
    conn = _conn()
    if at is None:
        rows = conn.execute(
            "SELECT * FROM facts WHERE case_id = ? AND invalid_at IS NULL",
            (case_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM facts WHERE case_id = ? AND valid_from <= ? "
            "AND (invalid_at IS NULL OR invalid_at > ?)",
            (case_id, at, at),
        ).fetchall()

    candidates = [_row_to_fact(r) for r in rows]

    best: dict[str, Fact] = {}
    for fact in candidates:
        cur = best.get(fact.path)
        if cur is None:
            best[fact.path] = fact
            continue
        if fact.authority > cur.authority:
            best[fact.path] = fact
        elif fact.authority == cur.authority and fact.valid_from > cur.valid_from:
            best[fact.path] = fact

    path_filter = set(paths) if paths is not None else None
    items: list[RecallItem] = []
    for path, fact in sorted(best.items()):
        pinned = fact.pinned_until is not None
        if path_filter is not None and path not in path_filter and not pinned:
            continue
        items.append(
            RecallItem(
                path=fact.path,
                value=fact.value,
                source=fact.source,
                authority=fact.authority,
                source_ref=fact.source_ref,
                valid_from=fact.valid_from,
                pinned_until=fact.pinned_until,
            )
        )

    return RecallResult(case_id=case_id, at=at, facts=items)


def forget(case_id: str, path: str, actor: str, reason: str) -> None:
    """Hard-delete value rows for path; retain tombstone audit."""
    conn = _conn()
    at = _now()
    rows = conn.execute(
        "SELECT * FROM facts WHERE case_id = ? AND path = ?",
        (case_id, path),
    ).fetchall()
    before = json.dumps(
        [
            {
                "fact_id": r["fact_id"],
                "value": json.loads(r["value"]),
                "valid_from": r["valid_from"],
                "invalid_at": r["invalid_at"],
            }
            for r in rows
        ]
    )

    try:
        conn.execute(
            "DELETE FROM facts WHERE case_id = ? AND path = ?",
            (case_id, path),
        )
        _write_audit(
            conn,
            fact_id=None,
            case_id=case_id,
            op="forget",
            reason=reason,
            before=before,
            after=None,
            actor=actor,
            at=at,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
