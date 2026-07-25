"""Slot registry (§4.5) — config, not model output."""

from __future__ import annotations

SLOT_REGISTRY: dict[str, dict[str, list[str]]] = {
    "prequal": {
        "required": ["loan.purpose", "property.address_id", "prefs.rate_type"],
        "secure": [],
    },
    "estimate_payment": {
        "required": ["loan.amount", "loan.product", "prefs.term"],
        "secure": [],
    },
    "income_update": {
        "required": [],
        "secure": ["income"],  # secure → route to capture flow, never chat
    },
}

# prompt_hint for checklist / secure handoff — never free-collect secure slots
PROMPT_HINTS: dict[str, str] = {
    "loan.purpose": "What is the loan purpose (purchase, refinance, cash-out)?",
    "property.address_id": "Which property address should we use for this case?",
    "prefs.rate_type": "Do you prefer a fixed or adjustable rate?",
    "loan.amount": "What loan amount should we estimate against?",
    "loan.product": "Which loan product are you considering?",
    "prefs.term": "What loan term (in years) do you prefer?",
    "income": "secure_capture",
    "prefs.contact_channel": "How should we contact you?",
}
