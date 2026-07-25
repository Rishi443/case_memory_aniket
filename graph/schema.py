"""Memgraph schema / constraints for the interaction + wiki graph."""

from __future__ import annotations

SCHEMA_STATEMENTS: list[str] = [
    "CREATE CONSTRAINT ON (c:Case) ASSERT c.case_id IS UNIQUE;",
    "CREATE CONSTRAINT ON (t:Turn) ASSERT t.turn_id IS UNIQUE;",
    "CREATE CONSTRAINT ON (s:Session) ASSERT s.session_id IS UNIQUE;",
    "CREATE CONSTRAINT ON (js:JourneyStep) ASSERT js.name IS UNIQUE;",
    "CREATE CONSTRAINT ON (i:Intent) ASSERT i.name IS UNIQUE;",
    "CREATE CONSTRAINT ON (w:WikiPage) ASSERT w.pageid IS UNIQUE;",
    "CREATE INDEX ON :Turn(at);",
    "CREATE INDEX ON :Case(case_id);",
    "CREATE INDEX ON :WikiPage(title);",
]


def apply_schema(run_cypher) -> None:
    for stmt in SCHEMA_STATEMENTS:
        try:
            run_cypher(stmt)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).lower()
            if "already" in msg or "exist" in msg:
                continue
            raise
