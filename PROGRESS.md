# Progress — case-memory

| Packet | Status | Branch | Notes |
|---|---|---|---|
| M-0 | done | `m-0-1-foundation` | scaffold, §4.1 migrations, fixtures |
| M-1 | done | `m-0-1-foundation` | commit_fact / recall / forget + §8 tests |
| M-2 | done | `m-2-ingest` | POST /v1/ingest/events + fixture adapter + idempotency; merged to main |
| M-3 | done | `m-3-4-behavior` | clarify_plan + SLOT_REGISTRY; test_clarify_ladder |
| M-4 | done | `m-3-4-behavior` | facts:propose + PII redactor; HTTP hard-reject |
| M-5 | done | `m-5-timeline-ui` | timeline API + provenance demo UI |
| M-6 | done | `m-6-va-bridge` | merged to main; can swap harness for production ingest |
| M-7 | pending | — | depends M-3, M-4 (merged) — ready to start |
| M-8 | done | `m-8-orchestrator-turn` | thin chat turn loop + Claude/httpx adapter; 57 tests green |

## Session (2026-07-24) — M-8

### Acceptance

- `POST /v1/turns` runs recall → model extraction → clarify policy → proposed
  commits → server-grounded reply.
- Claude is called server-side over the existing `httpx` dependency when
  `ANTHROPIC_API_KEY` is set; an offline deterministic extractor is used
  otherwise.
- The model can only propose allowlisted values. Every write still goes through
  `fact_engine.commit_fact()` at chat authority; hard fields reject and audit.
- SSN / income / credit turns route to secure capture before any model call and
  raw values are never echoed.
- `GET /v1/recall` exposes the frozen recall contract; `/chat` provides the
  browser interaction surface and displays recall provenance + turn trace.
- UI includes no seeded facts. Authoritative state enters through ingest.
- Ring-1 import grep guard prevents `fact_engine/`, `ingest/`, and `clarify/`
  from depending on the orchestrator or Claude.

### Files touched

- `orchestrator/{model,turn}.py`, `orchestrator/__init__.py`
- `api/main.py`, `ui/chat.html`
- `tests/test_orchestrator_turn.py`
- `Makefile`, `pyproject.toml`, `README.md`, `PROGRESS.md`

### Spec ambiguities

1. **`POST /v1/turns` is not a frozen §4.3 shape** — added as an orchestrator
   surface without changing existing frozen endpoints; proposed for a future
   decision-log entry if it should be frozen.
2. **Claude-over-httpx keeps the stack freeze** — Anthropic Messages HTTP API
   via already-pinned `httpx`; no Anthropic SDK and no new service.
3. **Orchestrator module boundary** — Ring-1 packages (`fact_engine/`,
   `ingest/`, `clarify/`) must not import orchestrator/Claude; Makefile
   grep-guard enforces it alongside the facts write-path guard.
4. **Model-written reply vs provenance rule** — model output is used only for
   intent / proposals. Factual response text is assembled deterministically
   from recall and commit outcomes.
5. **Conversation persistence** — this thin loop is stateless between requests;
   durable facts persist by `case_id`, while sessions/turn storage remain out
   of scope because v1 has no frozen schema for them.

## Session (2026-07-24) — M-5

Branch `m-5-timeline-ui` off main (M-2 merged). `pytest -q` green (45); `make grep-guard` OK.
Verified visually: server + fixture stream + chat/LOS arc → supersession struck through,
source badges (CHAT/LOS/FIXTURE), pinned markers, audit trail with commit/supersede/reject.

### Acceptance

- `GET /v1/cases/{id}/timeline` → full fact history incl. superseded rows (server-computed
  `status: live|superseded`) + `fact_audit` trail. Read-only assembly in `fact_engine/timeline.py`.
- `GET /demo` serves `ui/timeline.html`: renders server-assembled entries verbatim — source
  badges per source class, strikethrough + dim for superseded, pinned marker, audit ops.
  Zero business logic client-side (no status computation).
- Tests: supersession visible (single live per path, superseded rows carry `invalid_at`),
  provenance on every entry, chat-superseded-by-LOS arc, reject audit visible, pinned marker,
  badge markup served.

### Files touched

- `fact_engine/timeline.py`, `fact_engine/__init__.py`
- `api/main.py` (timeline + demo routes)
- `ui/timeline.html`
- `tests/test_timeline.py`

### Spec ambiguities

1. **Timeline response shape not frozen** — §4.3 says "fact history incl. superseded (audit view)".
   Used `{case_id, entries: [fact rows + status], audit: [fact_audit rows]}`.
2. **UI stack** — case-memory rules freeze Python/FastAPI and forbid new services; demo UI is a
   single static HTML page served by the existing app at `/demo` (fits §9 iframe/fetch coupling).

## Session (2026-07-24) — M-2 (merged)

### Acceptance criteria
- `POST /v1/ingest/events` batch endpoint; per-event `{committed|duplicate|rejected}`
- Dedupe on `(source, event_id)` via `consumed_events` in the same txn as `commit_fact`
- Event-type → `(path, field_class, authority)` mapping table in config covering every §4.4 type
- Fixture adapter streams `fixtures/` through the endpoint
- `test_ingest_idempotent`: same batch twice → identical DB state; second response all `duplicate`
- Mapping-table coverage test for every §4.4 event type
- Do not touch `fact_engine` internals

### Files touched
- `ingest/mapping.py`, `ingest/service.py`, `ingest/fixtures.py`, `ingest/__init__.py`
- `api/main.py` (unified with M-3/M-4 routes on merge)
- `cli/demo.py`
- `tests/test_ingest.py`
- `PROGRESS.md`

### Spec ambiguities
1. **Same txn with `commit_fact` owning `conn.commit()`** — insert `consumed_events` before calling `commit_fact`; its commit finalizes both rows. On validation `ValueError`, ingest rolls back the pending consumed insert.
2. **Mapping `path` vs `body.path`** — fixed for `stage.changed` (`stage`); other types require `body.path`. Conflict → rejected.
3. **`source=fixture` + `authority_source`** — facts stored as `source=fixture` with mimicked authority (M-1 convention); mapping supplies default authority when `authority_source` absent.

## Session (2026-07-24) — M-3 + M-4

Branch `m-3-4-behavior` off foundation. Merged to `main`.

### Acceptance

- **M-3:** `POST /v1/clarify_plan` → `{ready, missing_slots, resolved}` from `recall` + `SLOT_REGISTRY`; secure intents (`income_update`) return `prompt_hint=secure_capture`, never chat-collect. Planner calls engine only (no SQL).
- **M-4:** `POST /v1/facts:propose` → soft paths commit at authority 1; hard/link → `FactRejected` + audit `reject` (HTTP 409). Chat PII redactor rejects SSN/income/credit patterns before insert (audit `after` is `[REDACTED]`).
- **Tests:** `test_clarify_ladder` (rungs 1–5), redaction cases, hard-field rejection via HTTP.

### Spec ambiguities

1. **Secure routing in frozen response shape** — §4.3 only has `ready` / `missing_slots` / `resolved`. Secure slots appear in `missing_slots` with `prompt_hint="secure_capture"` (not free-text collect copy); `ready=false`.
2. **Ladder rung 3 via clarify_plan alone** — API has no proposed-entity input. Rung 3 asserted as: live link in `resolved` + chat propose of link path → 409 + tool (auth 2) supersede.
3. **HTTP status for FactRejected** — not frozen; used **409** with `{rejected, reason}` (audit already written).
4. **PII in audit `after`** — §7 says never echoed; reject audit stores `value: "[REDACTED]"`.

## Session (2026-07-24) — M-6

### Acceptance criteria (restated)
- `ingest/va_outbox.py`: poll VA `events` via `VA_LEDGER_DB`, map to §4.4 with `source=ledger` / `event_id=events.id`, POST batches, set `consumed_at`.
- `clients/recall_client.py`: httpx `/v1/recall` + `/v1/clarify_plan`, 300ms timeout, `MemoryUnavailable` soft-fail.
- E2E: ledger `action.completed` → fact with `source=ledger` and `source_ref=action_id`; kill memory mid-run → VA chat still answers from `report_status`.
- Both suites green when the peer is absent.

### Spec ambiguities
1. **VA outbox body → §4.4 path/value** — VA transition events carry no allowlisted path. Mapped `submit_document`/`initiate_rate_lock` terminals via a small default table; `detail.path`/`detail.value` override when present.
2. **`source_ref=action_id`** — §4.4 body is `{path,value,authority_source}`; added `action_id` so ingest can set `source_ref` to the VA action id (acceptance). Not a §4 schema change.
3. **Non-terminal transitions** — consumed without POST so the poller does not tight-loop.
4. **M-2 ingest** — previously e2e used `tests/support/memory_app.py` harness; production `/v1/ingest/events` is now on main.
