# Progress — case-memory

| Packet | Status | Branch | Notes |
|---|---|---|---|
| M-0 | done | `m-0-1-foundation` | scaffold, §4.1 migrations, fixtures |
| M-1 | done | `m-0-1-foundation` | commit_fact / recall / forget + §8 tests |
| M-2 | done | `m-2-ingest` | POST /v1/ingest/events + fixture adapter + idempotency; merged to main |
| M-3 | done | `m-3-4-behavior` | clarify_plan + SLOT_REGISTRY; test_clarify_ladder |
| M-4 | done | `m-3-4-behavior` | facts:propose + PII redactor; HTTP hard-reject |
| M-5 | pending | — | depends M-2 (now merged) |
| M-6 | done | `m-6-va-bridge` | merged to main; can swap harness for production ingest |
| M-7 | pending | — | depends M-3, M-4 |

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
