"""In-memory graph adapter for unit tests (no Docker / Bolt required)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from graph.journey import JourneyContext, journey_context
from journeys import get_journey, step_names


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class InMemoryGraphClient:
    name: str = "memory"
    turns: list[dict[str, Any]] = field(default_factory=list)
    wiki: list[dict[str, Any]] = field(default_factory=list)
    journey_steps: list[str] = field(default_factory=list)
    schema_applied: bool = False

    def ensure_schema(self) -> None:
        self.schema_applied = True

    def seed_journey(self, journey: dict[str, Any] | None = None) -> None:
        j = journey or get_journey()
        self.journey_steps = step_names(j)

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
        self.turns = [t for t in self.turns if t["turn_id"] != turn_id]
        self.turns.append(
            {
                "case_id": case_id,
                "turn_id": turn_id,
                "intent": intent,
                "session_id": session_id or f"session-{case_id}",
                "message_preview": (message_preview or "")[:200],
                "journey_step": journey_step,
                "at": at or _utcnow(),
            }
        )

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
        self.wiki = [w for w in self.wiki if not (w["case_id"] == case_id and w["pageid"] == pageid)]
        self.wiki.append(
            {
                "case_id": case_id,
                "title": title,
                "pageid": pageid,
                "url": url,
                "extract": extract[:500],
                "related_titles": list(related_titles or []),
                "source": "wikipedia",
            }
        )

    def recent_interactions(
        self, case_id: str, *, limit: int = 5
    ) -> list[dict[str, Any]]:
        rows = [t for t in self.turns if t["case_id"] == case_id]
        rows.sort(key=lambda t: t["at"], reverse=True)
        return rows[:limit]

    def wiki_pages_for_case(self, case_id: str, *, limit: int = 5) -> list[dict[str, Any]]:
        rows = [w for w in self.wiki if w["case_id"] == case_id]
        return rows[:limit]

    def journey_for_case(
        self,
        case_id: str,
        *,
        recall_items: list[dict[str, Any]],
        limit: int = 5,
    ) -> JourneyContext:
        return journey_context(
            recall_items=recall_items,
            recent_interactions=self.recent_interactions(case_id, limit=limit),
            wiki_pages=self.wiki_pages_for_case(case_id, limit=limit),
        )

    def close(self) -> None:
        return None
