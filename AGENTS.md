# AGENTS.md — case-memory

You are building the system defined in `case-memory-spec-v1.md`. Read it fully before writing code. The spec is the source of truth; this file is how you work. This repo is STANDALONE: never import from, or assume the presence of, the verified-actions repo except inside `ingest/va_outbox.py` and `clients/recall_client.py` (work packet M-6 only).

## Hard constraints
1. §4 (Frozen Interfaces) is immutable: schema, fact-engine contracts, API shapes, ingest event schema, slot registry shape. If a packet cannot be implemented as specced, STOP — write a proposed decision-log entry (§11 format) in your PR description and wait for approval. Do not improvise around frozen interfaces.
2. One work packet per branch/PR (`m-<n>-<slug>`). Do not start a packet whose dependencies aren't merged. Acceptance tests (§8) ship in the SAME PR and are the definition of done.
3. `fact_engine.commit_fact()` is the ONLY code path that writes to `facts`. No INSERT/UPDATE on `facts` anywhere else — not in adapters, not in migrations, not in test fixtures (fixtures call commit_fact). Enforce with a CI grep-guard on `INSERT INTO facts|UPDATE facts` outside `fact_engine/`.
4. Facts are superseded, never mutated: `invalid_at` is set on the old row, a new row is inserted. The only value deletion is `forget()` (tombstone audit row required). Never UPDATE a fact's `value`.
5. Authority is law: chat(1) may only commit `field_class='soft'`; a lower-authority write against a live higher-authority fact raises `FactRejected` and writes an `op='reject'` audit row. Silent drops are bugs.
6. Every fact mutation (commit/supersede/reject/forget) writes exactly one `fact_audit` row in the same transaction. A mutation without its audit row is a failed transaction, not a warning.
7. Ingest is idempotent by contract: dedupe on (source, event_id) via `consumed_events` in the same txn as the commit. Assume every producer is at-least-once.
8. PII: the redaction hook runs before insert for chat-source values; SSN/income/credit patterns are rejected, never stored, never echoed. No PII in embedding indexes (there are no embeddings in v1 — keep it that way). No raw sensitive values in recall responses — redacted handles only.
9. The LLM never writes: model output is `propose_fact` JSON handed to the engine. No code path may let model text reach SQL, fact values for hard fields, or stage transitions.
10. Stack frozen: Python 3.12, FastAPI, httpx, pytest, SQLite. No ORMs, no vector DBs, no graph DBs, no new services.

## Working style
- Before coding: restate the packet's acceptance criteria in the PR description and list files you'll touch. Keep diffs scoped.
- Property tests over example tests for invariants (single-live-fact, authority matrix): enumerate, don't sample.
- When a test fails, fix the code, not the test — unless the test contradicts §4 (then see rule 1).
- Update `PROGRESS.md` (packet, status, blockers, spec ambiguities encountered) at session end; parallel agents read it first.
- Integration code (M-6) must degrade softly: if the peer system is absent, adapters no-op with a logged notice and all other tests still pass.
