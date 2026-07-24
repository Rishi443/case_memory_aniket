"""Event-type → (path, field_class, authority) mapping (§4.4).

`path` may be a fixed allowlisted path, or None when the producer supplies
`body.path` (condition/doc/rate_lock/action payloads).
"""

from __future__ import annotations

from dataclasses import dataclass

# Every type listed in §4.4 must appear here (acceptance: mapping-table coverage).
EVENT_TYPES = frozenset(
    {
        "condition.status_changed",
        "doc.received",
        "rate_lock.set",
        "stage.changed",
        "action.completed",
        "action.failed",
    }
)


@dataclass(frozen=True)
class EventTypeMapping:
    path: str | None
    field_class: str
    authority: int


EVENT_TYPE_MAP: dict[str, EventTypeMapping] = {
    # LOS / SoR streams (authority 2)
    "condition.status_changed": EventTypeMapping(
        path=None, field_class="hard", authority=2
    ),
    "doc.received": EventTypeMapping(path=None, field_class="hard", authority=2),
    "rate_lock.set": EventTypeMapping(path=None, field_class="hard", authority=2),
    "stage.changed": EventTypeMapping(path="stage", field_class="hard", authority=2),
    # Ledger / Verified Actions (authority 3)
    "action.completed": EventTypeMapping(path=None, field_class="hard", authority=3),
    "action.failed": EventTypeMapping(path=None, field_class="hard", authority=3),
}

assert EVENT_TYPES == frozenset(EVENT_TYPE_MAP), "mapping must cover every §4.4 type"
