# Progress — case-memory

| Packet | Status | Branch | Notes |
|---|---|---|---|
| M-0 | done | `m-0-1-foundation` | scaffold, §4.1 migrations, fixtures |
| M-1 | done | `m-0-1-foundation` | commit_fact / recall / forget + §8 tests |
| M-2 | done | `m-2-ingest` | POST /v1/ingest/events + fixture adapter + idempotency; pytest 16 green |
| M-3 | pending | — | depends M-1 |
| M-4 | pending | — | depends M-1 |
| M-5 | pending | — | depends M-2 |
| M-6 | pending | — | depends M-2 + VA≥M4; skippable |
| M-7 | pending | — | depends M-3, M-4 |

## Session (2026-07-24) — M-2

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
- `api/main.py`
- `cli/demo.py`
- `tests/test_ingest.py`
- `PROGRESS.md`

### Spec ambiguities
1. **Same txn with `commit_fact` owning `conn.commit()`** — insert `consumed_events` before calling `commit_fact`; its commit finalizes both rows. On validation `ValueError`, ingest rolls back the pending consumed insert.
2. **Mapping `path` vs `body.path`** — fixed for `stage.changed` (`stage`); other types require `body.path`. Conflict → rejected.
3. **`source=fixture` + `authority_source`** — facts stored as `source=fixture` with mimicked authority (M-1 convention); mapping supplies default authority when `authority_source` absent.
