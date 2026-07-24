"""Fact engine — sole fact writer (§4.2)."""

from fact_engine.engine import (
    bind_connection,
    commit_fact,
    forget,
    recall,
    set_now,
    using_now,
)
from fact_engine.types import Fact, FactRejected, RecallItem, RecallResult

__all__ = [
    "Fact",
    "FactRejected",
    "RecallItem",
    "RecallResult",
    "bind_connection",
    "commit_fact",
    "forget",
    "recall",
    "set_now",
    "using_now",
]
