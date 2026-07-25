"""Journey context from active loan (default) pack + recall + graph reads."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from journeys import (
    get_journey,
    infer_step,
    missing_for_step,
    next_hint,
    step_names,
)


@dataclass
class JourneyContext:
    journey_id: str
    current_step: str
    journey_path: list[str]
    missing_requirements: list[str]
    next_hint: str | None
    allowed_intents: list[str]
    recent_interactions: list[dict[str, Any]] = field(default_factory=list)
    wiki_pages: list[dict[str, Any]] = field(default_factory=list)
    known_paths: list[str] = field(default_factory=list)
    citation_external: str = "Your loan file shows"
    citation_chat: str = "You mentioned"
    stage_fact: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def known_paths_from_recall(recall_items: list[dict[str, Any]]) -> list[str]:
    return sorted({str(i["path"]) for i in recall_items if i.get("path")})


def stage_from_recall(recall_items: list[dict[str, Any]]) -> str | None:
    for item in recall_items:
        if item.get("path") == "stage":
            raw = item.get("value")
            return str(raw).strip().lower() if raw is not None else None
    return None


def journey_context(
    *,
    recall_items: list[dict[str, Any]],
    recent_interactions: list[dict[str, Any]] | None = None,
    wiki_pages: list[dict[str, Any]] | None = None,
    step_override: str | None = None,
    journey_name: str | None = None,
) -> JourneyContext:
    journey = get_journey(journey_name)
    known = known_paths_from_recall(recall_items)
    known_set = set(known)
    stage = stage_from_recall(recall_items)
    if step_override:
        from journeys import step_by_name

        step = step_by_name(step_override, journey) or infer_step(
            known_set, journey, stage_fact=stage
        )
    else:
        step = infer_step(known_set, journey, stage_fact=stage)
    missing = missing_for_step(step, known_set)
    return JourneyContext(
        journey_id=journey["id"],
        current_step=step["name"],
        journey_path=step_names(journey),
        missing_requirements=missing,
        next_hint=next_hint(step),
        allowed_intents=list(step.get("allowed_intents") or ["general"]),
        recent_interactions=list(recent_interactions or []),
        wiki_pages=list(wiki_pages or []),
        known_paths=known,
        citation_external=journey.get("citation_external", "Your loan file shows"),
        citation_chat=journey.get("citation_chat", "You mentioned"),
        stage_fact=stage,
    )
