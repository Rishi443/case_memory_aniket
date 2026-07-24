"""Ingest adapters (fixtures, los-sync, optional VA outbox)."""

from ingest.fixtures import load_event_stream, stream_fixtures_to_ingest
from ingest.mapping import EVENT_TYPE_MAP, EVENT_TYPES
from ingest.service import process_batch, process_event

# va_outbox is imported explicitly: `from ingest import va_outbox` / `python -m ingest.va_outbox`

__all__ = [
    "EVENT_TYPE_MAP",
    "EVENT_TYPES",
    "load_event_stream",
    "process_batch",
    "process_event",
    "stream_fixtures_to_ingest",
]
