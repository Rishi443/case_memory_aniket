"""Clarify planner — ready / missing_slots / resolved from recall + SLOT_REGISTRY."""

from __future__ import annotations

from typing import Any

from clarify.slots import PROMPT_HINTS, SLOT_REGISTRY
from fact_engine import recall


class UnknownIntent(ValueError):
    """Intent not present in SLOT_REGISTRY."""


def clarify_plan(case_id: str, intent: str) -> dict[str, Any]:
    """Return §4.3 clarify_plan shape.

    Secure slots (registry ``secure``) always route to secure capture — they are
    listed with prompt_hint ``secure_capture`` and never treated as chat-collectable.
    """
    if intent not in SLOT_REGISTRY:
        raise UnknownIntent(f"unknown intent: {intent}")

    spec = SLOT_REGISTRY[intent]
    required = list(spec["required"])
    secure = list(spec["secure"])

    # Ladder rung 5: secure implicated → route, never free-collect in chat.
    if secure:
        return {
            "ready": False,
            "missing_slots": [
                {
                    "path": path,
                    "prompt_hint": PROMPT_HINTS.get(path, "secure_capture"),
                }
                for path in secure
            ],
            "resolved": {},
        }

    paths = required
    result = recall(case_id, paths=paths if paths else None)
    by_path = {item.path: item for item in result.facts}

    resolved: dict[str, Any] = {}
    missing_slots: list[dict[str, str]] = []

    for path in required:
        item = by_path.get(path)
        if item is None:
            missing_slots.append(
                {
                    "path": path,
                    "prompt_hint": PROMPT_HINTS.get(
                        path, f"Please provide {path}."
                    ),
                }
            )
        else:
            # Include provenance so callers can cite file vs conversational truth (§6.1–2).
            resolved[path] = {
                "value": item.value,
                "source": item.source,
                "authority": item.authority,
                "source_ref": item.source_ref,
                "valid_from": item.valid_from,
            }

    return {
        "ready": len(missing_slots) == 0,
        "missing_slots": missing_slots,
        "resolved": resolved,
    }
