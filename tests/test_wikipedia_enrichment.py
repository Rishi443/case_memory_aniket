"""Optional Wikipedia education remains graph-only and soft-degrading."""

from typing import Any
from unittest.mock import MagicMock

import httpx

from fact_engine import recall
from graph.memory import InMemoryGraphClient
from ingest.wikipedia import attach_wikipedia_explainer, fetch_wikipedia_summary


CASE = "CASE-WIKI"


class FakeResponse:
    status_code = 200

    def json(self) -> dict[str, Any]:
        return {
            "title": "Mortgage",
            "pageid": 123,
            "extract": "A mortgage is a loan secured by real property.",
            "content_urls": {
                "desktop": {"page": "https://en.wikipedia.org/wiki/Mortgage"}
            },
        }


def test_fetch_wikipedia_summary() -> None:
    client = MagicMock()
    client.get.return_value = FakeResponse()
    page = fetch_wikipedia_summary("Mortgage", client=client)
    assert page is not None
    assert page["title"] == "Mortgage"
    assert page["source"] == "wikipedia"


def test_enrichment_links_graph_without_writing_facts(conn) -> None:
    graph = InMemoryGraphClient()
    client = MagicMock()
    client.get.return_value = FakeResponse()
    result = attach_wikipedia_explainer(CASE, "Mortgage", graph=graph, client=client)
    assert result["linked"] is True
    assert graph.wiki_pages_for_case(CASE)[0]["source"] == "wikipedia"
    assert recall(CASE, paths=["loan.amount"]).facts == []


def test_wikipedia_soft_degrades_on_network_error() -> None:
    class Offline:
        def get(self, url: str) -> Any:
            raise httpx.ConnectError("offline")

        def close(self) -> None:
            return None

    assert fetch_wikipedia_summary("Mortgage", client=Offline()) is None
