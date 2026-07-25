"""Journey packs — loan is the product default; topic pack is optional/unused.

Journey step progress is inferred from recall + config and mirrored on Memgraph.
The frozen hard `stage` fact remains LOS/fixture-owned — journey config does not
write it from chat.
"""

from __future__ import annotations

import os
from typing import Any

from journeys.loan import LOAN_JOURNEY
from journeys.topic import TOPIC_JOURNEY

JOURNEY_PACKS: dict[str, dict[str, Any]] = {
    "loan": LOAN_JOURNEY,
    "topic": TOPIC_JOURNEY,  # optional alternate; not the product demo
}


def active_journey_name() -> str:
    name = os.environ.get("CASE_MEMORY_JOURNEY", "loan").strip().lower()
    return name if name in JOURNEY_PACKS else "loan"


def get_journey(name: str | None = None) -> dict[str, Any]:
    return JOURNEY_PACKS[name or active_journey_name()]


def step_names(journey: dict[str, Any] | None = None) -> list[str]:
    j = journey or get_journey()
    return [s["name"] for s in j["steps"]]


def step_by_name(name: str, journey: dict[str, Any] | None = None) -> dict[str, Any] | None:
    j = journey or get_journey()
    for step in j["steps"]:
        if step["name"] == name:
            return step
    return None


def infer_step(
    known_paths: set[str],
    journey: dict[str, Any] | None = None,
    *,
    stage_fact: str | None = None,
) -> dict[str, Any]:
    """Prefer live `stage` fact when it matches a journey step; else first incomplete."""
    j = journey or get_journey()
    steps = j["steps"]
    if stage_fact:
        for step in steps:
            if step["name"] == stage_fact:
                return step
    for step in steps:
        required = set(step.get("required_slots") or [])
        # Hard/link slots that chat cannot fill still count as "required" for
        # journey guidance; if missing, stay on this step.
        if not required.issubset(known_paths):
            return step
    return steps[-1]


def missing_for_step(
    step: dict[str, Any],
    known_paths: set[str],
) -> list[str]:
    return [s for s in (step.get("required_slots") or []) if s not in known_paths]


def next_hint(step: dict[str, Any]) -> str | None:
    return step.get("next_hint")
