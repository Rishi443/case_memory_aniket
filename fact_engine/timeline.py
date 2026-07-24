"""Read-only case timeline assembly — fact history incl. superseded (§4.3 audit view).

Server assembles everything the demo UI renders (status, badges data); the UI
has zero business logic per the working rules.
"""

from __future__ import annotations

import json
from typing import Any

from fact_engine.engine import _conn


def case_timeline(case_id: str) -> dict[str, Any]:
    """Full fact history for a case: every fact row (live and superseded) plus
    the fact_audit trail (commit/supersede/reject/forget)."""
    conn = _conn()

    fact_rows = conn.execute(
        "SELECT * FROM facts WHERE case_id = ? ORDER BY valid_from, path",
        (case_id,),
    ).fetchall()

    entries: list[dict[str, Any]] = []
    for row in fact_rows:
        entries.append(
            {
                "fact_id": row["fact_id"],
                "path": row["path"],
                "value": json.loads(row["value"]),
                "field_class": row["field_class"],
                "source": row["source"],
                "authority": row["authority"],
                "source_ref": row["source_ref"],
                "written_by": row["written_by"],
                "valid_from": row["valid_from"],
                "invalid_at": row["invalid_at"],
                "pinned_until": row["pinned_until"],
                # Server-computed status so the UI never derives state.
                "status": "superseded" if row["invalid_at"] is not None else "live",
            }
        )

    audit_rows = conn.execute(
        "SELECT id, fact_id, op, reason, before, after, actor, at "
        "FROM fact_audit WHERE case_id = ? ORDER BY id",
        (case_id,),
    ).fetchall()

    audit: list[dict[str, Any]] = []
    for row in audit_rows:
        audit.append(
            {
                "id": row["id"],
                "fact_id": row["fact_id"],
                "op": row["op"],
                "reason": row["reason"],
                "before": json.loads(row["before"]) if row["before"] else None,
                "after": json.loads(row["after"]) if row["after"] else None,
                "actor": row["actor"],
                "at": row["at"],
            }
        )

    return {"case_id": case_id, "entries": entries, "audit": audit}
