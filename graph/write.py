"""Write helpers for interaction / wiki graph nodes. Never touches facts."""

from __future__ import annotations

import logging
from typing import Any

from graph.client import GraphClient
from graph.journey import journey_context

logger = logging.getLogger("case_memory.graph")


def record_interaction(
    graph: GraphClient,
    *,
    case_id: str,
    turn_id: str,
    intent: str,
    recall_items: list[dict[str, Any]],
    message: str | None = None,
    session_id: str | None = None,
) -> bool:
    """Persist a turn node + journey-step edge. Returns False on soft-degrade."""
    if getattr(graph, "name", "null") == "null":
        return False
    try:
        ctx = journey_context(recall_items=recall_items)
        graph.record_interaction(
            case_id=case_id,
            turn_id=turn_id,
            intent=intent,
            session_id=session_id,
            message_preview=message,
            journey_step=ctx.current_step,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("graph record_interaction failed (soft-degrade): %s", exc)
        return False


def link_wikipedia(
    graph: GraphClient,
    *,
    case_id: str,
    title: str,
    pageid: str,
    url: str,
    extract: str,
    related_titles: list[str] | None = None,
) -> bool:
    if getattr(graph, "name", "null") == "null":
        return False
    try:
        graph.link_wiki_page(
            case_id=case_id,
            title=title,
            pageid=pageid,
            url=url,
            extract=extract,
            related_titles=related_titles,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("graph link_wikipedia failed (soft-degrade): %s", exc)
        return False
