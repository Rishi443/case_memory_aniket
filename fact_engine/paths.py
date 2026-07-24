"""Closed path allowlist (§3) with field class and JSON value type."""

from __future__ import annotations

from typing import Any, Callable

JsonType = Callable[[Any], bool]


def _is_str(v: Any) -> bool:
    return isinstance(v, str)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_str_or_null(v: Any) -> bool:
    return v is None or isinstance(v, str)


def _is_number_or_null(v: Any) -> bool:
    return v is None or _is_number(v)


def _is_str_list(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _is_stage(v: Any) -> bool:
    return v in {"discovery", "prequal", "docs", "underwriting", "closing"}


def _is_condition_status(v: Any) -> bool:
    return isinstance(v, str) and v in {
        "outstanding",
        "received",
        "cleared",
        "waived",
    }


def _is_occupancy(v: Any) -> bool:
    return v in {"primary", "secondary", "investment"}


def _is_borrower_role(v: Any) -> bool:
    return v in {"primary", "co"}


# path -> (field_class, type_predicate)
PATH_ALLOWLIST: dict[str, tuple[str, JsonType]] = {
    # hard
    "loan.amount": ("hard", _is_number),
    "loan.ltv": ("hard", _is_number),
    "stage": ("hard", _is_stage),
    "rate_lock.status": ("hard", _is_str),
    "rate_lock.rate": ("hard", _is_number_or_null),
    "rate_lock.expires_at": ("hard", _is_str_or_null),
    "conditions.COND-INCOME.status": ("hard", _is_condition_status),
    "conditions.COND-APPRAISAL.status": ("hard", _is_condition_status),
    "conditions.COND-TITLE.status": ("hard", _is_condition_status),
    # link
    "borrowers.primary.person_id": ("link", _is_str),
    "borrowers.primary.name": ("link", _is_str),
    "borrowers.primary.role": ("link", _is_borrower_role),
    "borrowers.co.person_id": ("link", _is_str),
    "borrowers.co.name": ("link", _is_str),
    "borrowers.co.role": ("link", _is_borrower_role),
    "property.address_id": ("link", _is_str),
    # soft (+ conversational slots not listed as hard/link in §3)
    "loan.purpose": ("soft", _is_str),
    "loan.product": ("soft", _is_str),
    "property.occupancy": ("soft", _is_occupancy),
    "prefs.rate_type": ("soft", _is_str),
    "prefs.term": ("soft", _is_number),
    "prefs.contact_channel": ("soft", _is_str),
    "open_questions": ("soft", _is_str_list),
}

SOURCE_AUTHORITY = {
    "ledger": 3,
    "los": 2,
    "tool": 2,
    "chat": 1,
}

VALID_SOURCES = frozenset({"ledger", "los", "chat", "tool", "fixture"})
VALID_FIELD_CLASSES = frozenset({"hard", "link", "soft"})


def resolve_field_class(path: str) -> str:
    if path not in PATH_ALLOWLIST:
        raise KeyError(path)
    return PATH_ALLOWLIST[path][0]


def validate_path_value(path: str, value: Any, field_class: str) -> None:
    if path not in PATH_ALLOWLIST:
        raise ValueError(f"path not on allowlist: {path}")
    expected_class, type_pred = PATH_ALLOWLIST[path]
    if field_class != expected_class:
        raise ValueError(
            f"field_class mismatch for {path}: got {field_class}, expected {expected_class}"
        )
    if not type_pred(value):
        raise ValueError(f"type validation failed for {path}: {value!r}")
