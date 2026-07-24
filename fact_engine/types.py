"""Fact engine types and errors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class FactRejected(Exception):
    """Raised when authority or chat/hard rules reject a commit (audit row written)."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class Fact:
    fact_id: str
    case_id: str
    path: str
    value: Any
    field_class: str
    source: str
    authority: int
    source_ref: str
    written_by: str
    valid_from: str
    invalid_at: str | None
    pinned_until: str | None


@dataclass(frozen=True)
class RecallItem:
    path: str
    value: Any
    source: str
    authority: int
    source_ref: str
    valid_from: str
    pinned_until: str | None = None


@dataclass(frozen=True)
class RecallResult:
    case_id: str
    at: str | None
    facts: list[RecallItem]
