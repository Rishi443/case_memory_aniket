.PHONY: api test demo chat grep-guard

api:
	uvicorn api.main:app --host 127.0.0.1 --port 8100 --reload

test: grep-guard
	pytest -q

demo:
	python -m cli.demo

chat:
	@echo "Open http://127.0.0.1:8100/chat  (set ANTHROPIC_API_KEY for Claude; else heuristic)"
	CASE_MEMORY_DB=$${CASE_MEMORY_DB:-case_memory.db} uvicorn api.main:app --host 127.0.0.1 --port 8100

grep-guard:
	python scripts/grep_guard.py
	@# Import boundary: memory core must not depend on the orchestrator / model.
	@! rg -n --glob 'fact_engine/**' --glob 'ingest/**' --glob 'clarify/**' -e 'orchestrator|anthropic|ANTHROPIC' . \
		|| (echo "grep-guard FAIL: Ring-1 packages must not import orchestrator/Claude" >&2; exit 1)

.PHONY: va-outbox
va-outbox:
	python -m ingest.va_outbox
