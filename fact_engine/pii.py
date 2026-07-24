"""PII redaction hook — runs before insert for chat-source values (§7)."""

from __future__ import annotations

import re
from typing import Any

from fact_engine.types import FactRejected

# SSN / income / credit — reject outright; never store, never echo.
_SSN = re.compile(
    r"(?<!\d)(\d{3}-\d{2}-\d{4}|\d{9})(?!\d)"
)
_INCOME = re.compile(
    r"\b(annual\s+income|gross\s+income|monthly\s+income|salary|wages)\b",
    re.IGNORECASE,
)
_CREDIT = re.compile(
    r"\b(credit\s*score|fico|social\s*security(\s*number)?|\bssn\b)\b",
    re.IGNORECASE,
)


def _scan_text(text: str) -> str | None:
    if _SSN.search(text):
        return "PII rejected: SSN pattern"
    if _CREDIT.search(text):
        return "PII rejected: credit/SSN pattern"
    if _INCOME.search(text):
        return "PII rejected: income pattern"
    return None


def _walk(value: Any) -> str | None:
    if isinstance(value, str):
        return _scan_text(value)
    if isinstance(value, dict):
        for v in value.values():
            reason = _walk(v)
            if reason:
                return reason
        return None
    if isinstance(value, list):
        for v in value:
            reason = _walk(v)
            if reason:
                return reason
        return None
    return None


def redact_chat_value(path: str, value: Any) -> Any:
    """Reject chat values that contain SSN/income/credit patterns.

    Raises FactRejected (caller writes audit reject). Value is never returned
    when PII is detected — callers must not echo the raw payload.
    """
    del path  # path-agnostic pattern scan; allowlist already gated hard fields
    reason = _walk(value)
    if reason is not None:
        raise FactRejected(reason)
    return value
