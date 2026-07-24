# Progress — case-memory

| Packet | Status | Branch | Notes |
|---|---|---|---|
| M-0 | done | `m-0-1-foundation` | scaffold, §4.1 migrations, fixtures |
| M-1 | done | `m-0-1-foundation` | commit_fact / recall / forget + §8 tests |
| M-2 | pending | — | depends M-1 |
| M-3 | pending | — | depends M-1 |
| M-4 | pending | — | depends M-1 |
| M-5 | pending | — | depends M-2 |
| M-6 | pending | — | depends M-2 + VA≥M4; skippable |
| M-7 | pending | — | depends M-3, M-4 |

## Session (2026-07-24)

Shipped M-0 + M-1 as two commits on `m-0-1-foundation`. `pytest -q` green (10); `make demo` loads fixture stream via `commit_fact` and prints recall with provenance; `make grep-guard` OK.

### Spec ambiguities encountered

1. **Unclassified paths** (`loan.purpose`, `loan.product`, `property.occupancy`) — §3 only lists hard/link/soft exemplars. Treated as **soft** so chat can fill slot-registry fields.
2. **Condition path shape** — model shows `conditions[].{condition_id,status}`. Used dotted `conditions.{COND_ID}.status` for event/fact addressing.
3. **`valid_from` absent from frozen `commit_fact` signature** — as-of / fixture timestamps need controllable time. Added `using_now` / `set_now` clock pin (not a signature change).
4. **DB connection not in frozen signatures** — SQLite needs a bound connection. Added `bind_connection()` contextvar helper; public `commit_fact`/`recall`/`forget` arg lists match §4.2.
5. **`forget` vs “never UPDATE value”** — implemented as `DELETE` of all rows for `(case_id, path)` + `op='forget'` tombstone audit (value gone, trail intact).
6. **Audit op on replace** — `commit` for first live insert; `supersede` when invalidating a live row; one audit row per mutation.
7. **`source=fixture` authority** — per schema comment (“fixture=source it mimics”), caller supplies mimicked authority; non-fixture sources must match `SOURCE_AUTHORITY`.

### Blockers

None.

### Parallelization note

After this branch merges, **M-2 / M-3 / M-4** only depend on M-1 and can run in parallel on separate branches.
