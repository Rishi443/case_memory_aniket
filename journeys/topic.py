"""Optional alternate journey pack (not the product demo). Kept for experiments."""

from __future__ import annotations

TOPIC_JOURNEY: dict = {
    "id": "topic",
    "label": "Topic research (optional)",
    "citation_external": "Wikipedia shows",
    "citation_chat": "You noted",
    "steps": [
        {
            "name": "explore",
            "required_slots": ["open_questions"],
            "allowed_intents": ["general"],
            "next_hint": "Optional pack — use CASE_MEMORY_JOURNEY=loan for the product demo.",
        },
    ],
}
