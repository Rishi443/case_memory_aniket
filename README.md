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

## Ask

```bash
# Optional Memgraph for the loan journey + interaction graph
make graph-up
export MEMGRAPH_URL=bolt://localhost:7687

# Perplexity-style ask UI with reasoning trace
make ask
# → http://127.0.0.1:8100/ask

```

If `ANTHROPIC_API_KEY` is absent, turns use a deterministic offline extractor.
`POST /v1/turns` returns a server-assembled `trace.steps` (recall, journey,
propose, clarify, graph_record). The `/ask` UI only renders that trace.

## Loan e2e

```bash
make e2e-ask
# Optional live graph: make graph-up first
```

Seeds fixture LOS events for `CASE-1001`, runs a heuristic turn, and asserts
the reply + loan journey trace.

## Optional educational enrichment

`POST /v1/enrich/wikipedia` can attach a Wikipedia summary to the case graph.
It appears as an explainer citation in the ask trace, never as LOS truth and
never as a hard loan fact. Network failures soft-degrade without affecting
turns or recall.

## Journey config

Default pack: `journeys/loan.py` (`CASE_MEMORY_JOURNEY=loan`) —
discovery → prequal → docs → underwriting → closing.
