"""Turn loop: recall → model extract → clarify → propose → reply with provenance."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from clarify import UnknownIntent, clarify_plan
from clarify.slots import SLOT_REGISTRY
from fact_engine import FactRejected, recall
from fact_engine.paths import PATH_ALLOWLIST, resolve_field_class
from fact_engine.pii import redact_chat_value
from fact_engine.types import RecallItem
from orchestrator.model import ModelClient, get_default_model


@dataclass
class ProposeOutcome:
    path: str
    value: Any
    status: str  # committed | rejected | skipped
    reason: str | None = None
    fact_id: str | None = None


@dataclass
class TurnResult:
    turn_id: str
    case_id: str
    reply: str
    intent: str
    model: str
    clarify: dict[str, Any] | None
    recall: list[dict[str, Any]]
    proposes: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _item_dict(item: RecallItem) -> dict[str, Any]:
    return {
        "path": item.path,
        "value": item.value,
        "source": item.source,
        "authority": item.authority,
        "source_ref": item.source_ref,
        "valid_from": item.valid_from,
        "pinned_until": item.pinned_until,
    }


def _cite_line(item: RecallItem) -> str:
    if item.authority >= 2 or item.source in {"los", "ledger", "tool"}:
        prefix = "Your loan file shows"
    else:
        prefix = "You mentioned"
    return f"{prefix} {item.path} = {item.value!r} (ref={item.source_ref})."


def _grounded_reply(
    facts: list[RecallItem],
    outcomes: list[ProposeOutcome],
) -> str:
    """Assemble a response only from committed facts and explicit outcomes."""
    lines = [_cite_line(item) for item in facts]
    committed = [outcome for outcome in outcomes if outcome.status == "committed"]
    for outcome in committed:
        lines.append(
            f"I saved {outcome.path} = {outcome.value!r} from this chat."
        )
    if not lines:
        lines.append(
            "No case facts yet — share a preference (e.g. fixed vs ARM) to get started."
        )
    rejected = [outcome for outcome in outcomes if outcome.status == "rejected"]
    if rejected:
        bits = "; ".join(f"{o.path}: {o.reason}" for o in rejected)
        lines.append(f"(Could not save from chat: {bits})")
    return "\n".join(lines)


def _checklist_reply(clarify: dict[str, Any]) -> str:
    missing = clarify.get("missing_slots") or []
    if not missing:
        return "I have what I need."
    # Secure capture short-circuit
    if any(m.get("prompt_hint") == "secure_capture" for m in missing):
        paths = ", ".join(m["path"] for m in missing)
        return (
            f"I can't collect {paths} in chat. "
            "Please continue in the secure capture flow."
        )
    lines = ["I still need a few details before I can proceed:"]
    for m in missing:
        lines.append(f"- {m.get('prompt_hint') or m['path']}")
    return "\n".join(lines)


def _apply_propose(
    case_id: str,
    turn_id: str,
    proposals: list[dict[str, Any]],
) -> list[ProposeOutcome]:
    """Hand model proposals to commit_fact at chat authority. Never trust hard fields."""
    from fact_engine import commit_fact

    outcomes: list[ProposeOutcome] = []
    for raw in proposals:
        path = raw.get("path")
        if not isinstance(path, str) or path not in PATH_ALLOWLIST:
            outcomes.append(
                ProposeOutcome(
                    path=str(path),
                    value=raw.get("value"),
                    status="skipped",
                    reason="path not on allowlist",
                )
            )
            continue
        value = raw.get("value")
        try:
            field_class = resolve_field_class(path)
        except KeyError:
            outcomes.append(
                ProposeOutcome(path=path, value=value, status="skipped", reason="unknown path")
            )
            continue
        try:
            fact = commit_fact(
                case_id,
                path,
                value,
                field_class,
                "chat",
                1,
                turn_id,
                "chat-orchestrator",
            )
            outcomes.append(
                ProposeOutcome(
                    path=path,
                    value=fact.value,
                    status="committed",
                    fact_id=fact.fact_id,
                )
            )
        except FactRejected as exc:
            outcomes.append(
                ProposeOutcome(
                    path=path,
                    value=value,
                    status="rejected",
                    reason=exc.reason,
                )
            )
        except ValueError as exc:
            outcomes.append(
                ProposeOutcome(
                    path=path,
                    value=value,
                    status="rejected",
                    reason=str(exc),
                )
            )
    return outcomes


def run_turn(
    case_id: str,
    message: str,
    *,
    intent: str | None = None,
    model: ModelClient | None = None,
    turn_id: str | None = None,
) -> TurnResult:
    """Execute one chat turn against case memory.

    Flow (§5): recall → model extract → clarify_plan → propose_fact → reply.
    Model never writes SQL; all commits go through commit_fact.
    """
    if not message or not message.strip():
        raise ValueError("message must be non-empty")

    turn_id = turn_id or f"turn-{uuid.uuid4()}"
    client = model or get_default_model()
    clean_message = message.strip()

    # Never send SSN/income/credit content to a remote model. The existing
    # compliance hook is deliberately reused so turn policy and fact commits
    # cannot drift. Sensitive turns route directly to secure capture.
    try:
        redact_chat_value("open_questions", clean_message)
    except FactRejected:
        secure = clarify_plan(case_id, "income_update")
        return TurnResult(
            turn_id=turn_id,
            case_id=case_id,
            reply=_checklist_reply(secure),
            intent="income_update",
            model="policy",
            clarify=secure,
            recall=[_item_dict(i) for i in recall(case_id).facts],
            proposes=[],
        )

    before = recall(case_id)
    recall_payload = [_item_dict(i) for i in before.facts]
    extraction = client.extract(
        user_message=clean_message,
        recall_json=json.dumps(recall_payload, default=str),
    )
    if not isinstance(extraction, dict):
        raise ValueError("model output must be a JSON object")

    resolved_intent = intent or str(extraction.get("intent") or "general")
    if resolved_intent not in SLOT_REGISTRY and resolved_intent != "general":
        resolved_intent = "general"

    raw_proposals = extraction.get("propose_facts") or []
    if not isinstance(raw_proposals, list) or not all(
        isinstance(item, dict) for item in raw_proposals
    ):
        raise ValueError("model propose_facts must be a list of objects")
    proposals = list(raw_proposals)
    propose_outcomes = _apply_propose(case_id, turn_id, proposals)

    clarify: dict[str, Any] | None = None
    if resolved_intent in SLOT_REGISTRY:
        try:
            clarify = clarify_plan(case_id, resolved_intent)
        except UnknownIntent:
            clarify = None

    after = recall(case_id)
    recall_after = [_item_dict(i) for i in after.facts]

    # Clarify-not-ready wins over model draft (ladder: ask, don't guess).
    if clarify is not None and not clarify.get("ready", True):
        reply = _checklist_reply(clarify)
    else:
        # The model classifies and proposes; server code assembles factual text
        # from recall and commit outcomes so an ungrounded draft cannot render.
        reply = _grounded_reply(after.facts, propose_outcomes)

    return TurnResult(
        turn_id=turn_id,
        case_id=case_id,
        reply=reply,
        intent=resolved_intent,
        model=client.name,
        clarify=clarify,
        recall=recall_after,
        proposes=[asdict(o) for o in propose_outcomes],
    )
