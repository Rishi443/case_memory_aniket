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

## Loan journey graph

The optional Memgraph service stores advisory journey steps and interaction
edges; authoritative loan facts remain in SQLite and are written only through
`fact_engine.commit_fact()`.

```bash
make graph-up
export MEMGRAPH_URL=bolt://localhost:7687
# Memgraph Lab: http://localhost:3000
```

The default config in `journeys/loan.py` defines
`discovery → prequal → docs → underwriting → closing`. If Memgraph is absent,
the graph client soft-degrades and the deterministic journey config remains
available.
