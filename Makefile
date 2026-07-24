.PHONY: api test demo grep-guard

api:
	uvicorn api.main:app --host 127.0.0.1 --port 8100 --reload

test: grep-guard
	pytest -q

demo:
	python -m cli.demo

grep-guard:
	python scripts/grep_guard.py

.PHONY: va-outbox
va-outbox:
	python -m ingest.va_outbox
