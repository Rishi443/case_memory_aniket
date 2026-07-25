"""Model clients for turn extraction. Claude via httpx; heuristic fallback when no key."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = "claude-haiku-4-5-20251001"

SYSTEM_PROMPT = """You are the extraction brain for a loan-case memory system.
You NEVER invent hard financial facts. You ONLY return JSON (no markdown) with this shape:
{
  "intent": "prequal" | "estimate_payment" | "income_update" | "general",
  "propose_facts": [{"path": "<allowlisted soft path>", "value": <json>}],
  "reply_draft": "<short helpful reply that cites recalled facts by source class>"
}

Rules:
- Soft paths only for propose_facts: prefs.rate_type, prefs.term, prefs.contact_channel,
  loan.purpose, loan.product, property.occupancy, open_questions.
- NEVER propose loan.amount, loan.ltv, stage, rate_lock.*, conditions.*, person ids.
- Prefer intent from the user message; use "general" if unclear.
- reply_draft must use "your loan file shows…" for authority>=2 facts and
  "you mentioned…" for chat/authority-1 facts. Do not invent values not in RECALL.
"""


class ModelClient(Protocol):
    name: str

    def extract(
        self,
        *,
        user_message: str,
        recall_json: str,
        journey_json: str | None = None,
    ) -> dict[str, Any]:
        """Return {intent, propose_facts, reply_draft}."""


@dataclass
class ClaudeModel:
    """Anthropic Messages API over httpx (stack-frozen: no SDK dependency)."""

    api_key: str
    model: str = DEFAULT_MODEL
    timeout: float = 30.0
    name: str = "claude"

    def extract(
        self,
        *,
        user_message: str,
        recall_json: str,
        journey_json: str | None = None,
    ) -> dict[str, Any]:
        journey_block = ""
        if journey_json:
            journey_block = (
                f"JOURNEY (advisory interaction graph — not authoritative facts):\n"
                f"{journey_json}\n\n"
            )
        payload = {
            "model": self.model,
            "max_tokens": 1024,
            "system": SYSTEM_PROMPT,
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"RECALL (authoritative memory for this case):\n{recall_json}\n\n"
                        f"{journey_block}"
                        f"USER MESSAGE:\n{user_message}\n\n"
                        "Return JSON only."
                    ),
                }
            ],
        }
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(ANTHROPIC_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        text = "".join(
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        )
        return _parse_model_json(text)


@dataclass
class HeuristicModel:
    """Deterministic offline extractor — used when ANTHROPIC_API_KEY is unset."""

    name: str = "heuristic"

    def extract(
        self,
        *,
        user_message: str,
        recall_json: str,
        journey_json: str | None = None,
    ) -> dict[str, Any]:
        _ = journey_json  # advisory only; heuristic stays deterministic
        msg = user_message.lower()
        intent = "general"
        if any(w in msg for w in ("income", "paystub", "w2", "salary")):
            intent = "income_update"
        elif any(w in msg for w in ("payment", "estimate", "monthly")):
            intent = "estimate_payment"
        elif any(w in msg for w in ("prequal", "pre-qual", "qualify", "pre qualification")):
            intent = "prequal"
        elif any(w in msg for w in ("buy", "purchase", "refi", "refinance", "rate type", "fixed", "arm")):
            intent = "prequal"

        proposes: list[dict[str, Any]] = []
        if re.search(r"\bfixed\b", msg):
            proposes.append({"path": "prefs.rate_type", "value": "fixed"})
        elif re.search(r"\b(arm|adjustable)\b", msg):
            proposes.append({"path": "prefs.rate_type", "value": "arm"})

        if re.search(r"\bpurchase\b", msg):
            proposes.append({"path": "loan.purpose", "value": "purchase"})
        elif re.search(r"\brefi(nance)?\b", msg):
            proposes.append({"path": "loan.purpose", "value": "refinance"})

        term = re.search(r"\b(\d{1,2})\s*[- ]?year", msg)
        if term:
            proposes.append({"path": "prefs.term", "value": int(term.group(1))})

        # Soft product hints
        if "conventional" in msg:
            proposes.append({"path": "loan.product", "value": "conventional_30"})

        recall_items = json.loads(recall_json) if recall_json else []
        reply = _heuristic_reply(intent, recall_items, proposes)
        return {
            "intent": intent,
            "propose_facts": proposes,
            "reply_draft": reply,
        }


def _heuristic_reply(
    intent: str,
    recall_items: list[dict[str, Any]],
    proposes: list[dict[str, Any]],
) -> str:
    if not recall_items and not proposes:
        return "I don't have case facts yet — tell me your rate preference or loan purpose."
    parts: list[str] = []
    for item in recall_items:
        cite = _cite(item.get("authority", 1), item.get("source", "chat"))
        parts.append(f"{cite} {item['path']} = {item['value']!r}.")
    for p in proposes:
        parts.append(f"I'll note {p['path']} = {p['value']!r} from this chat.")
    if intent == "income_update":
        parts.append("Income updates must go through secure capture — I won't collect that here.")
    return " ".join(parts)


def _cite(authority: int, source: str) -> str:
    if authority >= 2 or source in {"los", "ledger", "tool"}:
        return "Your loan file shows"
    return "You mentioned"


def _parse_model_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("model output is not an object")
    return {
        "intent": data.get("intent") or "general",
        "propose_facts": list(data.get("propose_facts") or []),
        "reply_draft": data.get("reply_draft") or "",
    }


def get_default_model() -> ModelClient:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if key:
        model = os.environ.get("ANTHROPIC_MODEL", DEFAULT_MODEL)
        return ClaudeModel(api_key=key, model=model)
    return HeuristicModel()
