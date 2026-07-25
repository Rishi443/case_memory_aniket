# case-memory

Standalone grounded-recall service for loan case memory.

See `case-memory-spec-v1.md` and `AGENTS.md`.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
make test
make demo
make api
```

## Chat turn loop

Run a persistent local API and open `http://127.0.0.1:8100/chat`:

```bash
# Claude via the Anthropic Messages API (the key stays server-side)
export ANTHROPIC_API_KEY="..."
make chat
```

If `ANTHROPIC_API_KEY` is absent, the same endpoint runs with a deterministic
offline extractor so the UI and policy path remain testable. `POST /v1/turns`
executes:

1. authoritative case recall;
2. intent and soft-fact extraction;
3. deterministic clarify / secure-capture policy;
4. proposed writes through `fact_engine.commit_fact()` only;
5. a server-assembled response with provenance.

The browser never receives the Anthropic key. SSN, income, and credit text is
intercepted before any remote model call. The chat page contains no seeded
facts; authoritative state must arrive through `/v1/ingest/events`.
