"""Turn loop: recall → journey → extract → clarify → propose → reply + loan trace."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from clarify import UnknownIntent, clarify_plan
from clarify.slots import SLOT_REGISTRY
from fact_engine import FactRejected, recall
from fact_engine.paths import PATH_ALLOWLIST, resolve_field_class
from fact_engine.pii import redact_chat_value
from fact_engine.types import RecallItem
from graph.client import GraphClient, get_graph_client
from graph.write import record_interaction
from orchestrator.model import ModelClient, get_default_model

logger = logging.getLogger("case_memory.orchestrator")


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
    journey: dict[str, Any] | None = None
    graph: str = "null"
    trace: dict[str, Any] = field(default_factory=lambda: {"steps": []})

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


def _cite_line(item: RecallItem, *, external: str, chat: str) -> str:
    if item.authority >= 2 or item.source in {"los", "ledger", "tool", "fixture"}:
        prefix = external
    else:
        prefix = chat
    return f"{prefix} {item.path} = {item.value!r} (ref={item.source_ref})."


def _grounded_reply(
    facts: list[RecallItem],
    outcomes: list[ProposeOutcome],
    *,
    external: str = "Your loan file shows",
    chat: str = "You mentioned",
) -> str:
    lines = [_cite_line(item, external=external, chat=chat) for item in facts]
    committed = [outcome for outcome in outcomes if outcome.status == "committed"]
    for outcome in committed:
        lines.append(f"I saved {outcome.path} = {outcome.value!r} from this chat.")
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


def _safe_journey(
    graph: GraphClient,
    case_id: str,
    recall_items: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        return graph.journey_for_case(case_id, recall_items=recall_items).to_dict()
    except Exception as exc:  # noqa: BLE001
        logger.warning("journey context failed (soft-degrade): %s", exc)
        from graph.journey import journey_context

        return journey_context(recall_items=recall_items).to_dict()


def _build_trace(
    *,
    recall_items: list[dict[str, Any]],
    journey: dict[str, Any] | None,
    graph_name: str,
    intent: str,
    model_name: str,
    propose_outcomes: list[ProposeOutcome],
    clarify: dict[str, Any] | None,
    recorded: bool,
) -> dict[str, Any]:
    """Server-assembled loan reasoning steps for /ask (UI renders only)."""
    steps: list[dict[str, Any]] = []
    j = journey or {}

    fact_refs = [
        {
            "type": "fact",
            "path": item["path"],
            "source": item.get("source"),
            "authority": item.get("authority"),
            "source_ref": item.get("source_ref"),
            "value": item.get("value"),
        }
        for item in recall_items
    ]
    steps.append(
        {
            "id": "recall",
            "kind": "recall",
            "title": "Authoritative recall",
            "summary": (
                f"{len(recall_items)} live fact(s) from case memory"
                if recall_items
                else "No live facts yet"
            ),
            "refs": fact_refs,
            "highlight": [r["path"] for r in fact_refs],
        }
    )

    recent = j.get("recent_interactions") or []
    current = j.get("current_step")
    missing = j.get("missing_requirements") or []
    wiki = j.get("wiki_pages") or []
    journey_refs: list[dict[str, Any]] = []
    if current:
        journey_refs.append({"type": "journey_step", "name": current})
    if j.get("stage_fact"):
        journey_refs.append({"type": "stage_fact", "name": j["stage_fact"]})
    for slot in missing:
        journey_refs.append({"type": "missing_slot", "path": slot})
    for ix in recent:
        journey_refs.append(
            {
                "type": "interaction",
                "turn_id": ix.get("turn_id"),
                "intent": ix.get("intent"),
                "journey_step": ix.get("journey_step"),
            }
        )
    steps.append(
        {
            "id": "journey",
            "kind": "journey",
            "title": "Loan journey graph",
            "summary": (
                f"pack={j.get('journey_id', 'loan')}; step={current or 'unknown'}; "
                f"missing={', '.join(missing) or 'none'}; "
                f"{len(recent)} interaction(s); graph={graph_name}"
            ),
            "available": graph_name not in {"null", ""},
            "refs": journey_refs,
            "highlight": (
                ([f"step:{current}"] if current else [])
                + [f"slot:{s}" for s in missing]
                + [f"turn:{ix.get('turn_id')}" for ix in recent if ix.get("turn_id")]
            ),
            "journey": j,
        }
    )

    # Optional educational wiki enrichment — never SoR / never hard fields.
    if wiki:
        steps.append(
            {
                "id": "explainer",
                "kind": "explainer",
                "title": "Policy / explainer (Wikipedia)",
                "summary": f"{len(wiki)} educational citation(s) — not loan SoR",
                "refs": [
                    {
                        "type": "wikipedia",
                        "title": w.get("title"),
                        "url": w.get("url"),
                        "extract": (w.get("extract") or "")[:280],
                    }
                    for w in wiki
                ],
                "highlight": [f"wiki:{w.get('title')}" for w in wiki],
            }
        )

    steps.append(
        {
            "id": "extract",
            "kind": "extract",
            "title": "Model extraction",
            "summary": f"model={model_name}; intent={intent}",
            "refs": [{"type": "intent", "name": intent}, {"type": "model", "name": model_name}],
            "highlight": [f"intent:{intent}"],
        }
    )

    propose_refs = [
        {
            "type": "propose",
            "path": o.path,
            "value": o.value,
            "status": o.status,
            "reason": o.reason,
            "fact_id": o.fact_id,
        }
        for o in propose_outcomes
    ]
    steps.append(
        {
            "id": "propose",
            "kind": "propose",
            "title": "Propose → commit_fact",
            "summary": (
                f"{len(propose_outcomes)} proposal(s): "
                + ", ".join(f"{o.path}={o.status}" for o in propose_outcomes)
                if propose_outcomes
                else "No soft-fact proposals"
            ),
            "refs": propose_refs,
            "highlight": [o.path for o in propose_outcomes],
        }
    )

    clarify_refs: list[dict[str, Any]] = []
    if clarify:
        for m in clarify.get("missing_slots") or []:
            clarify_refs.append(
                {"type": "slot", "path": m.get("path"), "prompt_hint": m.get("prompt_hint")}
            )
        for path in clarify.get("resolved") or []:
            clarify_refs.append({"type": "resolved", "path": path})
    steps.append(
        {
            "id": "clarify",
            "kind": "clarify",
            "title": "Clarify policy",
            "summary": (
                (
                    "ready"
                    if clarify.get("ready")
                    else f"missing {len(clarify.get('missing_slots') or [])} slot(s)"
                )
                if clarify
                else "No slot checklist for this intent"
            ),
            "refs": clarify_refs,
            "highlight": [r["path"] for r in clarify_refs if r.get("path")],
            "clarify": clarify,
        }
    )

    steps.append(
        {
            "id": "graph_record",
            "kind": "graph_record",
            "title": "Record interaction",
            "summary": (
                "Turn node written to loan interaction graph"
                if recorded
                else "Skipped — graph unavailable (soft-degrade)"
            ),
            "available": recorded,
            "refs": [],
            "highlight": [],
        }
    )
    return {"steps": steps}


def run_turn(
    case_id: str,
    message: str,
    *,
    intent: str | None = None,
    model: ModelClient | None = None,
    turn_id: str | None = None,
    graph: GraphClient | None = None,
) -> TurnResult:
    """Execute one loan-case chat turn.

    Flow: recall → journey context → model extract → clarify → propose → reply
    + server-assembled trace. Graph soft-degrades; facts only via commit_fact.
    """
    if not message or not message.strip():
        raise ValueError("message must be non-empty")

    turn_id = turn_id or f"turn-{uuid.uuid4()}"
    client = model or get_default_model()
    graph_client = graph if graph is not None else get_graph_client()
    clean_message = message.strip()

    try:
        redact_chat_value("open_questions", clean_message)
    except FactRejected:
        secure = clarify_plan(case_id, "income_update")
        before = recall(case_id)
        recall_payload = [_item_dict(i) for i in before.facts]
        journey = _safe_journey(graph_client, case_id, recall_payload)
        trace = _build_trace(
            recall_items=recall_payload,
            journey=journey,
            graph_name=getattr(graph_client, "name", "null"),
            intent="income_update",
            model_name="policy",
            propose_outcomes=[],
            clarify=secure,
            recorded=False,
        )
        return TurnResult(
            turn_id=turn_id,
            case_id=case_id,
            reply=_checklist_reply(secure),
            intent="income_update",
            model="policy",
            clarify=secure,
            recall=recall_payload,
            proposes=[],
            journey=journey,
            graph=getattr(graph_client, "name", "null"),
            trace=trace,
        )

    before = recall(case_id)
    recall_payload = [_item_dict(i) for i in before.facts]
    journey = _safe_journey(graph_client, case_id, recall_payload)

    extraction = client.extract(
        user_message=clean_message,
        recall_json=json.dumps(recall_payload, default=str),
        journey_json=json.dumps(journey, default=str),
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
    propose_outcomes = _apply_propose(case_id, turn_id, list(raw_proposals))

    clarify: dict[str, Any] | None = None
    if resolved_intent in SLOT_REGISTRY:
        try:
            clarify = clarify_plan(case_id, resolved_intent)
        except UnknownIntent:
            clarify = None

    after = recall(case_id)
    recall_after = [_item_dict(i) for i in after.facts]
    journey_final = _safe_journey(graph_client, case_id, recall_after)
    external = journey_final.get("citation_external") or "Your loan file shows"
    chat = journey_final.get("citation_chat") or "You mentioned"

    if clarify is not None and not clarify.get("ready", True):
        reply = _checklist_reply(clarify)
    else:
        reply = _grounded_reply(
            after.facts, propose_outcomes, external=external, chat=chat
        )

    recorded = record_interaction(
        graph_client,
        case_id=case_id,
        turn_id=turn_id,
        intent=resolved_intent,
        recall_items=recall_after,
        message=clean_message,
    )
    journey_final = _safe_journey(graph_client, case_id, recall_after)

    trace = _build_trace(
        recall_items=recall_after,
        journey=journey_final,
        graph_name=getattr(graph_client, "name", "null"),
        intent=resolved_intent,
        model_name=client.name,
        propose_outcomes=propose_outcomes,
        clarify=clarify,
        recorded=recorded,
    )

    return TurnResult(
        turn_id=turn_id,
        case_id=case_id,
        reply=reply,
        intent=resolved_intent,
        model=client.name,
        clarify=clarify,
        recall=recall_after,
        proposes=[asdict(o) for o in propose_outcomes],
        journey=journey_final,
        graph=getattr(graph_client, "name", "null"),
        trace=trace,
    )
