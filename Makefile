.PHONY: api test demo ask grep-guard graph-up graph-down e2e-ask va-outbox

api:
	uvicorn api.main:app --host 127.0.0.1 --port 8100 --reload

test: grep-guard
	pytest -q

demo:
	python -m cli.demo

ask:
	@echo "Open http://127.0.0.1:8100/ask  (loan journey + reasoning trace)"
	@echo "Optional: make graph-up && export MEMGRAPH_URL=bolt://localhost:7687"
	CASE_MEMORY_DB=$${CASE_MEMORY_DB:-case_memory.db} CASE_MEMORY_JOURNEY=loan uvicorn api.main:app --host 127.0.0.1 --port 8100

graph-up:
	docker compose up -d
	@echo "Memgraph bolt://localhost:7687  Lab http://localhost:3000"

graph-down:
	docker compose down

e2e-ask:
	@echo "Loan e2e: fixture seed → journey → turn → trace (Memgraph optional)"
	CASE_MEMORY_JOURNEY=loan python scripts/e2e_ask.py

grep-guard:
	python scripts/grep_guard.py
	@# Import boundary: memory core must not depend on orchestrator / Claude / graph drivers.
	@! rg -n --glob 'fact_engine/**' --glob 'clarify/**' -e 'orchestrator|anthropic|ANTHROPIC|neo4j|MemgraphClient' . \
		|| (echo "grep-guard FAIL: Ring-1 fact_engine/clarify must not import orchestrator/Claude/Memgraph" >&2; exit 1)
	@! rg -n --glob 'ingest/**' -e 'orchestrator|anthropic|ANTHROPIC|neo4j|GraphDatabase|MemgraphClient' . \
		|| (echo "grep-guard FAIL: ingest must not import orchestrator/Claude/neo4j driver" >&2; exit 1)

va-outbox:
	python -m ingest.va_outbox
