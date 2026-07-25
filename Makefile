.PHONY: api test demo grep-guard graph-up graph-down

api:
	uvicorn api.main:app --host 127.0.0.1 --port 8100 --reload

test: grep-guard
	pytest -q

demo:
	python -m cli.demo

graph-up:
	docker compose up -d
	@echo "Memgraph bolt://localhost:7687  Lab http://localhost:3000"

graph-down:
	docker compose down

grep-guard:
	python scripts/grep_guard.py
	@# Import boundary: memory core must not depend on orchestrator / model / graph drivers.
	@! rg -n --glob 'fact_engine/**' --glob 'clarify/**' -e 'orchestrator|anthropic|ANTHROPIC|neo4j|MemgraphClient' . \
		|| (echo "grep-guard FAIL: Ring-1 fact_engine/clarify must not import orchestrator/Claude/Memgraph" >&2; exit 1)
	@! rg -n --glob 'ingest/**' -e 'orchestrator|anthropic|ANTHROPIC|neo4j|GraphDatabase|MemgraphClient' . \
		|| (echo "grep-guard FAIL: ingest must not import orchestrator/Claude/neo4j driver" >&2; exit 1)

.PHONY: va-outbox
va-outbox:
	python -m ingest.va_outbox
