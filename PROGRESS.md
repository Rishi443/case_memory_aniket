# Progress — case-memory

| Packet | Status | Branch | Notes |
|---|---|---|---|
| M-0 | done | `m-0-1-foundation` | scaffold, §4.1 migrations, fixtures |
| M-1 | done | `m-0-1-foundation` | commit_fact / recall / forget + §8 tests |
| M-2 | pending | — | depends M-1; M-6 e2e uses test harness ingest until M-2 merges |
| M-3 | pending | — | depends M-1 |
| M-4 | pending | — | depends M-1 |
| M-5 | pending | — | depends M-2 |
| M-6 | in progress | `m-6-va-bridge` | Contract A outbox + Contract B recall client |
| M-7 | pending | — | depends M-3, M-4 |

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
