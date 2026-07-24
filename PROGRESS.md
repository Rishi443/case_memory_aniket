# Progress — case-memory

| Packet | Status | Branch | Notes |
|---|---|---|---|
| M-0 | done | `m-0-1-foundation` | scaffold, §4.1 migrations, fixtures |
| M-1 | done | `m-0-1-foundation` | commit_fact / recall / forget + §8 tests |
| M-2 | in progress | `m-2-ingest` | uncommitted in the `case_memory_aniket_m2` worktree |
| M-3 | done | `m-3-4-behavior` | clarify_plan + SLOT_REGISTRY; test_clarify_ladder |
| M-4 | done | `m-3-4-behavior` | facts:propose + PII redactor; HTTP hard-reject |
| M-5 | blocked | — | depends M-2 (not merged) |
| M-6 | done | `m-6-va-bridge` | merged to `main`; ingest harness until M-2 lands |
| M-7 | pending | — | depends M-3, M-4 |

## Session (2026-07-24) — M-3 + M-4

Branch `m-3-4-behavior` off foundation. `pytest -q` green (25); `make grep-guard` OK.

### Acceptance

- **M-3:** `POST /v1/clarify_plan` → `{ready, missing_slots, resolved}` from `recall` + `SLOT_REGISTRY`; secure intents (`income_update`) return `prompt_hint=secure_capture`, never chat-collect. Planner calls engine only (no SQL).
- **M-4:** `POST /v1/facts:propose` → soft paths commit at authority 1; hard/link → `FactRejected` + audit `reject` (HTTP 409). Chat PII redactor rejects SSN/income/credit patterns before insert (audit `after` is `[REDACTED]`).
- **Tests:** `test_clarify_ladder` (rungs 1–5), redaction cases, hard-field rejection via HTTP.

### Files touched

- `clarify/slots.py`, `clarify/planner.py`, `clarify/__init__.py`
- `api/main.py`
- `fact_engine/pii.py`, `fact_engine/engine.py` (PII reject audit)
- `db/connection.py` (`check_same_thread=False` for FastAPI worker threads)
- `tests/test_clarify_and_propose.py`

### Spec ambiguities

1. **Secure routing in frozen response shape** — §4.3 only has `ready` / `missing_slots` / `resolved`. Secure slots appear in `missing_slots` with `prompt_hint="secure_capture"` (not free-text collect copy); `ready=false`.
2. **Ladder rung 3 via clarify_plan alone** — API has no proposed-entity input. Rung 3 asserted as: live link in `resolved` + chat propose of link path → 409 + tool (auth 2) supersede.
3. **HTTP status for FactRejected** — not frozen; used **409** with `{rejected, reason}` (audit already written).
4. **PII in audit `after`** — §7 says never echoed; reject audit stores `value: "[REDACTED]"`.

### Blockers

None for M-3/M-4. **M-5 is blocked**: it depends on M-2, whose ingest work is still
uncommitted in the `case_memory_aniket_m2` worktree. Merge M-2 before starting M-5 —
the "supersession visible" acceptance criterion runs off the fixture ingest stream.

## Session (2026-07-24) — M-6

### Acceptance criteria (restated)
- `ingest/va_outbox.py`: poll VA `events` via `VA_LEDGER_DB`, map to §4.4 with `source=ledger` / `event_id=events.id`, POST batches, set `consumed_at`.
- `clients/recall_client.py`: httpx `/v1/recall` + `/v1/clarify_plan`, 300ms timeout, `MemoryUnavailable` soft-fail.
- E2E: ledger `action.completed` → fact with `source=ledger` and `source_ref=action_id`; kill memory mid-run → VA chat still answers from `report_status`.
- Both suites green when the peer is absent.

### Files touched (case-memory)
- `clients/recall_client.py`, `clients/__init__.py`
- `ingest/va_outbox.py`
- `tests/test_m6_va_bridge.py`, `tests/support/memory_app.py`
- `pyproject.toml` (include `clients*`)

### Peer repo (verified-actions `m-6-memory-bridge`)
- Vendored `clients/recall_client.py`
- `api/chat.py` status path tries recall, catches `MemoryUnavailable`, replies from `report_status`
- `tests/test_memory_degraded.py`

### Spec ambiguities
1. **VA outbox body → §4.4 path/value** — VA transition events carry no allowlisted path. Mapped `submit_document`/`initiate_rate_lock` terminals via a small default table; `detail.path`/`detail.value` override when present.
2. **`source_ref=action_id`** — §4.4 body is `{path,value,authority_source}`; added `action_id` so ingest can set `source_ref` to the VA action id (acceptance). Not a §4 schema change.
3. **Non-terminal transitions** — consumed without POST so the poller does not tight-loop.
4. **M-2 ingest not merged** — e2e uses `tests/support/memory_app.py` harness implementing `/v1/ingest/events` + `/v1/recall` over `commit_fact`. Swap to production routes when M-2 lands.

### Blockers
- Soft dependency on M-2 for production ingest route (harness covers acceptance meanwhile).
