"""PII redaction hook — full chat redaction rules land in M-4; passthrough for M-1."""

from __future__ import annotations

from typing import Any


def redact_chat_value(path: str, value: Any) -> Any:
    """Run before insert for chat-source values. M-1: identity; M-4: SSN/income reject."""
    return value
