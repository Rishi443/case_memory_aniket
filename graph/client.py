"""Graph client protocol + factory. Soft-degrades when Memgraph is unreachable."""

from __future__ import annotations

import logging
import os
from typing import Any, Protocol

from graph.journey import JourneyContext

logger = logging.getLogger("case_memory.graph")

DEFAULT_MEMGRAPH_URL = "bolt://localhost:7687"


class GraphClient(Protocol):
    """Advisory interaction graph. Must never write to SQLite facts."""

    name: str

    def ensure_schema(self) -> None: ...

    def seed_journey(self, journey: dict[str, Any] | None = None) -> None: ...

    def record_interaction(
        self,
        *,
        case_id: str,
        turn_id: str,
        intent: str,
        session_id: str | None = None,
        message_preview: str | None = None,
        journey_step: str | None = None,
        at: str | None = None,
    ) -> None: ...

    def link_wiki_page(
        self,
        *,
        case_id: str,
        title: str,
        pageid: str,
        url: str,
        extract: str,
        related_titles: list[str] | None = None,
    ) -> None: ...

    def recent_interactions(
        self, case_id: str, *, limit: int = 5
    ) -> list[dict[str, Any]]: ...

    def wiki_pages_for_case(self, case_id: str, *, limit: int = 5) -> list[dict[str, Any]]: ...

    def journey_for_case(
        self,
        case_id: str,
        *,
        recall_items: list[dict[str, Any]],
        limit: int = 5,
    ) -> JourneyContext: ...

    def close(self) -> None: ...


class NullGraphClient:
    """No-op client used when Memgraph is down or explicitly disabled."""

    name = "null"

    def ensure_schema(self) -> None:
        return None

    def seed_journey(self, journey: dict[str, Any] | None = None) -> None:
        return None

    def record_interaction(
        self,
        *,
        case_id: str,
        turn_id: str,
        intent: str,
        session_id: str | None = None,
        message_preview: str | None = None,
        journey_step: str | None = None,
        at: str | None = None,
    ) -> None:
        return None

    def link_wiki_page(
        self,
        *,
        case_id: str,
        title: str,
        pageid: str,
        url: str,
        extract: str,
        related_titles: list[str] | None = None,
    ) -> None:
        return None

    def recent_interactions(
        self, case_id: str, *, limit: int = 5
    ) -> list[dict[str, Any]]:
        return []

    def wiki_pages_for_case(self, case_id: str, *, limit: int = 5) -> list[dict[str, Any]]:
        return []

    def journey_for_case(
        self,
        case_id: str,
        *,
        recall_items: list[dict[str, Any]],
        limit: int = 5,
    ) -> JourneyContext:
        from graph.journey import journey_context

        return journey_context(recall_items=recall_items)

    def close(self) -> None:
        return None


def memgraph_url() -> str:
    return (
        os.environ.get("MEMGRAPH_URL")
        or os.environ.get("NEO4J_URI")
        or DEFAULT_MEMGRAPH_URL
    ).strip()


def graph_disabled() -> bool:
    flag = os.environ.get("CASE_MEMORY_GRAPH", "auto").strip().lower()
    return flag in {"0", "false", "off", "null", "none"}


def get_graph_client() -> GraphClient:
    """Return a live Memgraph client, or NullGraphClient on any failure."""
    if graph_disabled():
        return NullGraphClient()
    try:
        from graph.memgraph import MemgraphClient

        client = MemgraphClient(memgraph_url())
        client.ensure_schema()
        client.seed_journey()
        return client
    except Exception as exc:  # noqa: BLE001 — soft-degrade is the contract
        logger.warning(
            "Memgraph unavailable (%s); journey graph disabled for this process",
            exc,
        )
        return NullGraphClient()
