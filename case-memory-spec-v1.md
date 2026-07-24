# Spec v1: Case Memory (`case-memory`)

**Status:** v1 · Standalone system; optional integration with Verified Actions (`action-ledger`) via two contracts (§9).
**Doc conventions:** identical to Verified Actions — agents append to §11 Decision Log; §4 Frozen Interfaces requires an approved decision-log entry to change; one work packet per PR; acceptance tests ship in the same PR.

---

## 1. Product definition

**Feature:** Grounded Recall — the chatbot's memory of a loan case is typed, provenance-tracked, and authority-ranked. The bot never recalls a fact it cannot source, never lets a conversational claim shadow a system-of-record value, and asks slot-targeted clarifying questions instead of guessing.

**Module:** `case-memory` — a standalone service owning three memory layers for a loan case:

| Layer | What | Lifetime | Writer |
|---|---|---|---|
| Case state (mirror) | Application id, stage, product, condition/doc statuses | Durable; synced from systems of record | ingest adapters only |
| Durable facts | Typed, case-linked working set: entity links, soft prefs, resolved slots | Durable, versioned, supersession not deletion | fact engine only |
| Dialog context | Last N turns + rolling summary per session | Short; compressed | summarizer |

**Core rules (from which everything follows):**
1. **LLM proposes, tools commit.** The model may emit `propose_fact`; only the fact engine validates (type, allowlist, authority) and commits. Hard financial fields are never committable from conversation.
2. **Authority ranks truth.** `ledger(3) > los(2) > chat(1)`. A read resolves conflicts by authority, never by recency across authority levels.
3. **Provenance or it doesn't exist.** Every fact carries `source`, `source_ref`, `written_by`, `valid_from`, `invalid_at`. Facts are superseded, never deleted (except compliance deletion, §7).
4. **Clarify beats guess.** Intents declare required slots; missing slots trigger a checklist-style clarify turn, resolved per the ladder in §6.

**Standalone story:** runs with zero Verified Actions presence. Ingest adapters accept fixture streams (fake LOS snapshots, scripted chat turns); the demo is memory-native: watch a fact get asserted in chat, superseded by an LOS sync, and the recall answer flip with a visible provenance chain.

**v1 non-goals:** vector search (roadmap: policy/FAQ corpus only, never PII chat), graph engine (bi-temporal-lite table is deliberate), multi-case cross-borrower identity resolution, real LOS connectors.

---

## 2. Architecture

```
┌ Clients ────────────────────────────────────────────────┐
│ Chat orchestrator · Verified Actions (optional) · Demo UI│
└───────┬────────────────────────────────▲────────────────┘
        │ propose_fact / turns            │ recall / clarify_plan
┌───────▼────────────────────────────────┴────────────────┐
│ case-memory API (FastAPI :8100)                          │
│  /v1/recall  /v1/facts:propose  /v1/clarify_plan         │
│  /v1/ingest/events  /v1/cases/{id}/timeline  /v1/forget  │
├──────────────────────────────────────────────────────────┤
│ Fact engine (sole fact writer)                           │
│  validate(type, allowlist) → authority check →           │
│  supersede-and-insert txn → audit row                    │
├────────────┬──────────────────┬──────────────────────────┤
│ Ingest     │ Clarify planner  │ Summarizer (dialog layer)│
│ adapters   │ (slot registry)  │                          │
│  fixtures/ │                  │                          │
│  los-sync/ │                  │                          │
│  va-outbox*│  (*optional)     │                          │
└────────────┴──────────────────┴──────────────────────────┘
              SQLite: facts · fact_audit · case_state ·
                      dialog_summaries · slot_registry(config)
```

The **fact engine** is to this system what `transition()` is to Verified Actions: the single write path, transactional, audited, and the locus of every invariant test.

---

## 3. Data model highlights

Typed a-priori schema (values are structured objects with system-of-record ids; keys are closed):

```
case_id
borrowers[].{role: primary|co, person_id, name}
property.{address_id, occupancy}
loan.{purpose, product, amount, ltv}
stage ∈ {discovery, prequal, docs, underwriting, closing}
conditions[].{condition_id, status}
rate_lock.{status, rate, expires_at}         # pinned: never pruned/summarized away
prefs.{rate_type, term, contact_channel}
open_questions[]
```

**Field classes** (drives write authority): `hard` (loan.amount, ltv, rate_lock.*, conditions.*, stage) — system-written only; `link` (borrower/property resolution) — disambiguation tool only; `soft` (prefs.*, open_questions) — committable from validated `propose_fact`.

---

## 4. Frozen interfaces

### 4.1 Schema (SQLite; Postgres-compatible)

```sql
CREATE TABLE facts (
  fact_id     TEXT PRIMARY KEY,
  case_id     TEXT NOT NULL,
  path        TEXT NOT NULL,               -- allowlisted dotted path, e.g. 'loan.amount'
  value       TEXT NOT NULL,               -- JSON
  field_class TEXT NOT NULL CHECK (field_class IN ('hard','link','soft')),
  source      TEXT NOT NULL CHECK (source IN ('ledger','los','chat','tool','fixture')),
  authority   INTEGER NOT NULL,            -- ledger=3, los/tool=2, chat=1, fixture=source it mimics
  source_ref  TEXT NOT NULL,               -- event_id | action_id | turn_id | doc_id
  written_by  TEXT NOT NULL,               -- adapter/tool identity
  valid_from  TEXT NOT NULL,
  invalid_at  TEXT,                        -- supersession, never UPDATE of value
  pinned_until TEXT
);
CREATE INDEX idx_facts_live ON facts(case_id, path) WHERE invalid_at IS NULL;

CREATE TABLE fact_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fact_id TEXT, case_id TEXT NOT NULL, op TEXT NOT NULL
    CHECK (op IN ('commit','supersede','reject','forget')),
  reason TEXT, before TEXT, after TEXT, actor TEXT NOT NULL, at TEXT NOT NULL
);

CREATE TABLE case_state (
  case_id TEXT NOT NULL, snapshot TEXT NOT NULL,   -- JSON mirror of SoR
  source TEXT NOT NULL, as_of TEXT NOT NULL,
  PRIMARY KEY (case_id, as_of)
);

CREATE TABLE dialog_summaries (
  case_id TEXT NOT NULL, session_id TEXT NOT NULL,
  summary TEXT NOT NULL, turns_through INTEGER NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (case_id, session_id)
);

CREATE TABLE consumed_events (                      -- ingest idempotency
  source TEXT NOT NULL, event_id TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (source, event_id)
);
```

### 4.2 Fact engine contract (sole writer)

```python
def commit_fact(case_id, path, value, field_class, source, authority,
                source_ref, written_by, pinned_until=None) -> Fact
    # ONE txn: allowlist+type validation → authority rule (chat may write only
    # field_class='soft'; equal-or-higher authority required to supersede a live fact;
    # a lower-authority write against a live higher-authority fact → op='reject' audit
    # row, raises FactRejected) → set invalid_at on the superseded live fact →
    # insert new fact → fact_audit row. PII redaction hook runs BEFORE insert (§7).

def recall(case_id, paths=None, at=None) -> RecallResult
    # Live facts (or as-of `at` — bi-temporal-lite), conflict-resolved by authority
    # then recency; each item carries {value, source, authority, source_ref, valid_from}.
    # Pinned facts always included regardless of `paths` filtering.

def forget(case_id, path, actor, reason) -> None
    # Compliance deletion: hard-deletes value content, retains a tombstone audit row.
```

### 4.3 API surface

```
POST /v1/ingest/events        {source, events:[{event_id, type, case_id, body, at}]}
                              → per-event {committed|duplicate|rejected}; idempotent on (source,event_id)
POST /v1/facts:propose        {case_id, path, value, turn_id}   # chat-authority write path
GET  /v1/recall?case_id=&paths=&at=
POST /v1/clarify_plan         {case_id, intent} → {ready:bool, missing_slots:[{path, prompt_hint}], resolved:{...}}
GET  /v1/cases/{id}/timeline  → fact history incl. superseded (audit view)
POST /v1/forget               {case_id, path, actor, reason}
```

### 4.4 Ingest event schema (the inbound contract — what any producer must emit)

```json
{"event_id":"...", "type":"condition.status_changed | doc.received | rate_lock.set | stage.changed | action.completed | action.failed",
 "case_id":"...", "body":{"path":"...", "value":..., "authority_source":"los|ledger"}, "at":"ISO-8601"}
```

### 4.5 Slot registry (config, not model output)

```python
SLOT_REGISTRY = {
  "prequal":          {"required": ["loan.purpose","property.address_id","prefs.rate_type"], "secure": []},
  "estimate_payment": {"required": ["loan.amount","loan.product","prefs.term"], "secure": []},
  "income_update":    {"required": [], "secure": ["income"]},   # secure → route to capture flow, never chat
}
```

---

## 5. Engineering flow (recall-augmented turn)

1. Turn in → orchestrator calls `GET /v1/recall` (case state + live facts + pinned) and loads dialog summary.
2. Intent classified → `POST /v1/clarify_plan`. `ready=false` → render slot checklist question (one turn, all missing slots); `secure` slot implicated → route to secure-capture handoff, never collect in chat.
3. Model output may include `propose_fact` items → `POST /v1/facts:propose` → fact engine validates: soft path on the allowlist → commit at authority 1; hard path → `FactRejected` + audit `reject` (the rejection is itself demo material).
4. Ingest runs continuously: adapters POST batches to `/v1/ingest/events`; `consumed_events` dedupes; each event maps to `commit_fact` at authority 2–3, superseding chat facts silently — the next `recall` simply resolves differently.
5. Reply generation receives recall results *with provenance*; templates cite source class ("your loan file shows…" vs "you mentioned…") — the linguistic surface of the authority model.

## 6. Fact-vs-clarify ladder (behavioral spec, eval-enforced)

1. Case/SoR value exists → use it, cite it as file truth.
2. Durable fact exists and the question is underspecified → use it, cite source class.
3. New named entity conflicts with a live link fact → disambiguate; on confirmation, supersede the link fact via the disambiguation tool (authority 2).
4. Required slot missing for the intent → slot-checklist clarify (one consolidated question).
5. SSN / income / credit → never guess, never free-collect; secure-capture route.

## 7. Compliance

PII redaction hook in `commit_fact` (before insert): `chat`-source values pass a redactor; SSN/income patterns are rejected outright (audit `reject`, user redirected per ladder rule 5). Prompt hygiene: recall responses expose redacted handles for sensitive values; tools fetch actual values server-side. `POST /v1/forget` implements right-to-delete with tombstone audit. Every fact mutation has a `fact_audit` row with before/after and actor.

## 8. Tests (named, CI-blocking)

| Test | Proves |
|---|---|
| test_ingest_idempotent | same (source,event_id) twice → one fact, one audit commit |
| test_supersession_single_live | never two live facts per (case_id, path) — property test |
| test_authority_precedence | chat write vs live LOS fact → rejected; LOS write supersedes chat |
| test_hard_field_from_chat_rejected | propose loan.amount via chat → FactRejected + audit |
| test_pinned_survives | pinned rate_lock fact present in every recall regardless of filters/summary windows |
| test_asof_recall | recall(at=T) returns the fact valid at T after later supersession |
| test_clarify_ladder | table-driven over §6 rungs incl. secure-slot routing |
| test_forget_tombstone | value gone, audit trail intact |

## 9. Integration with Verified Actions (the two contracts)

**Contract A — inbound (events):** Verified Actions' outbox consumer becomes a thin adapter (`ingest/va_outbox.py`, lives in the case-memory repo) that reads the ledger `events` table (or receives webhooks) and POSTs §4.4 batches with `source="ledger"`, `event_id = events.id`, authority 3. Idempotency is owned here by `consumed_events` — VA needs zero changes beyond what's already specced (the outbox exists).

**Contract B — outbound (recall):** two VA call sites, both read-only: (1) the chat orchestrator calls `recall` + `clarify_plan` when assembling turns; (2) the Temporal **client interceptor** (per the interceptor rules: client-side only — runs once, outside the sandbox, never replayed) fetches a `memory_snapshot` and injects it into `ActionRequest`. No memory I/O in workflow or activity interceptors, ever (replay/retry double-write).

**Isolation guarantees:** case-memory never writes to the ledger; VA never writes facts directly; the only shared knowledge is the two schemas above, both versioned (`type` strings, response shapes). Either system runs, demos, and tests alone: VA falls back to `report_status`-only replies if :8100 is down (degraded, still honest); case-memory demos on fixture adapters. UI: the memory panel in VA's turn trace is an iframe/fetch against `/v1/cases/{id}/timeline` — presentation-level coupling only.

## 10. Work packets

| WP | Scope | Depends | Acceptance |
|---|---|---|---|
| M-0 | Repo scaffold, schema, migrations, fixtures | — | fixtures load; schema tests |
| M-1 | Fact engine (`commit_fact`/`recall`/`forget`) | M-0 | supersession, authority, hard-reject, asof, forget tests |
| M-2 | Ingest API + fixture adapter + idempotency | M-1 | test_ingest_idempotent; demo fixture stream runs |
| M-3 | Clarify planner + slot registry | M-1 | test_clarify_ladder |
| M-4 | propose_fact path + PII redactor | M-1 | hard-field rejection; redaction cases |
| M-5 | Timeline API + minimal demo UI (fact timeline w/ provenance) | M-2 | supersession visible; source badges |
| M-6 | VA outbox adapter (Contract A) + recall client lib (Contract B) | M-2, VA≥M4 | end-to-end: ledger completion → fact → recall cites 'ledger' |
| M-7 | Evals: ladder + citation-vocabulary cases (gt.jsonl) | M-3, M-4 | report.json; regressions vs prev |

M-6 is the only packet that touches the other system, and it is skippable — M-0..M-5 + M-7 is the complete standalone deliverable.

## 11. Decision log

| # | Decision | Rationale |
|---|---|---|
| 1 | Bi-temporal-lite table, not a graph engine | Supersession + as-of queries capture the demo-able property; graph is roadmap |
| 2 | Closed fact schema (a-priori paths) | Free keys are unauditable; compliance requires a reviewable surface |
| 3 | LLM proposes, engine commits; hard fields never from chat | Money/PII facts must be system-written; rejection is audited, not silent |
| 4 | Ingest idempotency owned by consumer (`consumed_events`) | Producers stay dumb; at-least-once delivery assumed everywhere |
| 5 | Memory enrichment via Temporal client interceptor only | Workflow/activity interceptors replay/retry → double-writes and nondeterminism |
| 6 | Degraded-but-honest fallback when memory is down | VA replies from ledger only; availability coupling stays soft |
