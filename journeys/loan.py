"""Loan application journey — product default (discovery → closing)."""

from __future__ import annotations

LOAN_JOURNEY: dict = {
    "id": "loan",
    "label": "Loan application",
    "citation_external": "Your loan file shows",
    "citation_chat": "You mentioned",
    "steps": [
        {
            "name": "discovery",
            "required_slots": ["prefs.contact_channel"],
            "allowed_intents": ["prequal", "general"],
            "next_hint": "How should we contact you?",
        },
        {
            "name": "prequal",
            "required_slots": ["loan.purpose", "property.address_id", "prefs.rate_type"],
            "allowed_intents": ["prequal", "general"],
            "next_hint": "Need purpose, property, and rate preference for prequal.",
        },
        {
            "name": "docs",
            "required_slots": ["loan.product", "prefs.term"],
            "allowed_intents": ["estimate_payment", "prequal", "general"],
            "next_hint": "Which product and term?",
        },
        {
            "name": "underwriting",
            "required_slots": ["loan.amount", "loan.ltv"],
            "allowed_intents": ["income_update", "general"],
            "next_hint": "Hard loan fields must come from LOS/fixture — not chat.",
        },
        {
            "name": "closing",
            "required_slots": ["rate_lock.status"],
            "allowed_intents": ["general"],
            "next_hint": "Rate lock status arrives from LOS/ledger.",
        },
    ],
}
