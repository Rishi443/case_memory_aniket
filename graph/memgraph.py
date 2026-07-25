"""Memgraph Bolt client (neo4j driver). Soft-degrade owned by get_graph_client()."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from graph.journey import JourneyContext, journey_context
from graph.schema import apply_schema
from journeys import get_journey, step_names

logger = logging.getLogger("case_memory.graph")


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemgraphClient:
    name = "memgraph"

    def __init__(self, url: str, *, auth: tuple[str, str] | None = None) -> None:
        from neo4j import GraphDatabase

        self._url = url
        self._driver = GraphDatabase.driver(url, auth=auth or ("", ""))
        with self._driver.session() as session:
            session.run("RETURN 0").consume()

    def _run(self, cypher: str, **params: Any) -> list[dict[str, Any]]:
        with self._driver.session() as session:
            result = session.run(cypher, **params)
            return [dict(record) for record in result]

    def ensure_schema(self) -> None:
        apply_schema(lambda stmt: self._run(stmt))

    def seed_journey(self, journey: dict[str, Any] | None = None) -> None:
        j = journey or get_journey()
        names = step_names(j)
        prev = None
        for i, name in enumerate(names):
            self._run(
                """
                MERGE (js:JourneyStep {name: $name})
                SET js.ord = $ord, js.journey_id = $journey_id
                """,
                name=name,
                ord=i,
                journey_id=j["id"],
            )
            if prev is not None:
                self._run(
                    """
                    MATCH (a:JourneyStep {name: $a}), (b:JourneyStep {name: $b})
                    MERGE (a)-[:NEXT]->(b)
                    """,
                    a=prev,
                    b=name,
                )
            prev = name

    def record_interaction(
        self,
        *,
        case_id: str,
        turn_id: str,
        intent: str,
        session_id: str | None = None,
        message_preview: str | None = None,
        journey_step: str | None = None,
        at: str | None = None,
    ) -> None:
        sid = session_id or f"session-{case_id}"
        when = at or _utcnow()
        preview = (message_preview or "")[:200]
        self._run(
            """
            MERGE (c:Case {case_id: $case_id})
            MERGE (s:Session {session_id: $session_id})
            MERGE (s)-[:FOR_CASE]->(c)
            MERGE (t:Turn {turn_id: $turn_id})
            SET t.intent = $intent,
                t.message_preview = $message_preview,
                t.at = $at,
                t.journey_step = $journey_step
            MERGE (s)-[:HAS_TURN]->(t)
            MERGE (t)-[:ABOUT]->(c)
            MERGE (i:Intent {name: $intent})
            MERGE (t)-[:HAS_INTENT]->(i)
            """,
            case_id=case_id,
            session_id=sid,
            turn_id=turn_id,
            intent=intent,
            message_preview=preview,
            at=when,
            journey_step=journey_step,
        )
        if journey_step:
            self._run(
                """
                MATCH (t:Turn {turn_id: $turn_id}), (c:Case {case_id: $case_id})
                MERGE (js:JourneyStep {name: $journey_step})
                MERGE (t)-[:AT_STEP]->(js)
                MERGE (c)-[:CURRENT_STEP]->(js)
                """,
                turn_id=turn_id,
                case_id=case_id,
                journey_step=journey_step,
            )

    def link_wiki_page(
        self,
        *,
        case_id: str,
        title: str,
        pageid: str,
        url: str,
        extract: str,
        related_titles: list[str] | None = None,
    ) -> None:
        self._run(
            """
            MERGE (c:Case {case_id: $case_id})
            MERGE (w:WikiPage {pageid: $pageid})
            SET w.title = $title,
                w.url = $url,
                w.extract = $extract,
                w.source = 'wikipedia'
            MERGE (c)-[:CITED]->(w)
            """,
            case_id=case_id,
            pageid=str(pageid),
            title=title,
            url=url,
            extract=(extract or "")[:2000],
        )
        for rel in related_titles or []:
            if not rel or rel == title:
                continue
            self._run(
                """
                MATCH (w:WikiPage {pageid: $pageid})
                MERGE (r:WikiPage {title: $rel})
                ON CREATE SET r.pageid = $rel_id, r.source = 'wikipedia'
                MERGE (w)-[:RELATED_TO]->(r)
                """,
                pageid=str(pageid),
                rel=rel,
                rel_id=f"title:{rel}",
            )

    def recent_interactions(
        self, case_id: str, *, limit: int = 5
    ) -> list[dict[str, Any]]:
        rows = self._run(
            """
            MATCH (c:Case {case_id: $case_id})<-[:ABOUT]-(t:Turn)
            OPTIONAL MATCH (t)-[:AT_STEP]->(js:JourneyStep)
            OPTIONAL MATCH (t)<-[:HAS_TURN]-(s:Session)
            RETURN t.turn_id AS turn_id,
                   t.intent AS intent,
                   t.at AS at,
                   t.message_preview AS message_preview,
                   coalesce(t.journey_step, js.name) AS journey_step,
                   s.session_id AS session_id
            ORDER BY t.at DESC
            LIMIT $limit
            """,
            case_id=case_id,
            limit=limit,
        )
        return [
            {
                "case_id": case_id,
                "turn_id": row.get("turn_id"),
                "intent": row.get("intent"),
                "at": row.get("at"),
                "message_preview": row.get("message_preview"),
                "journey_step": row.get("journey_step"),
                "session_id": row.get("session_id"),
            }
            for row in rows
        ]

    def wiki_pages_for_case(self, case_id: str, *, limit: int = 5) -> list[dict[str, Any]]:
        rows = self._run(
            """
            MATCH (c:Case {case_id: $case_id})-[:CITED]->(w:WikiPage)
            RETURN w.title AS title,
                   w.pageid AS pageid,
                   w.url AS url,
                   w.extract AS extract,
                   w.source AS source
            LIMIT $limit
            """,
            case_id=case_id,
            limit=limit,
        )
        return [
            {
                "case_id": case_id,
                "title": row.get("title"),
                "pageid": row.get("pageid"),
                "url": row.get("url"),
                "extract": row.get("extract"),
                "source": row.get("source") or "wikipedia",
            }
            for row in rows
        ]

    def journey_for_case(
        self,
        case_id: str,
        *,
        recall_items: list[dict[str, Any]],
        limit: int = 5,
    ) -> JourneyContext:
        return journey_context(
            recall_items=recall_items,
            recent_interactions=self.recent_interactions(case_id, limit=limit),
            wiki_pages=self.wiki_pages_for_case(case_id, limit=limit),
        )

    def close(self) -> None:
        self._driver.close()
