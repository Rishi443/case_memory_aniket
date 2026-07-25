"""Optional Wikipedia enrichment — educational citations only, never loan SoR.

Fetches a page summary via Wikimedia REST API (httpx). Soft-degrades offline.
Does NOT invent hard loan fields. Optional soft seed of prefs via fixture is
out of scope here; callers may link pages onto the graph for /ask explainer
trace steps.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from graph.client import GraphClient, get_graph_client
from graph.write import link_wikipedia

logger = logging.getLogger("case_memory.ingest.wikipedia")

WIKI_SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary/{title}"
DEFAULT_TITLE = "Mortgage"


def fetch_wikipedia_summary(
    title: str = DEFAULT_TITLE,
    *,
    client: httpx.Client | None = None,
    timeout: float = 8.0,
) -> dict[str, Any] | None:
    """Return {title, pageid, url, extract, related_titles} or None on failure."""
    url = WIKI_SUMMARY_URL.format(title=quote(title.replace(" ", "_"), safe=""))
    own = client is None
    http = client or httpx.Client(timeout=timeout, headers={"User-Agent": "case-memory/0.1"})
    try:
        resp = http.get(url)
        if resp.status_code != 200:
            logger.warning("wikipedia summary HTTP %s for %r", resp.status_code, title)
            return None
        data = resp.json()
        extract = data.get("extract") or data.get("description") or ""
        pageid = str(data.get("pageid") or data.get("titles", {}).get("canonical") or title)
        page_url = (
            (data.get("content_urls") or {}).get("desktop", {}).get("page")
            or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
        )
        related: list[str] = []
        # REST summary has no links; keep empty — RELATED_TO filled only when caller supplies.
        return {
            "title": data.get("title") or title,
            "pageid": pageid,
            "url": page_url,
            "extract": extract,
            "related_titles": related,
            "source": "wikipedia",
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("wikipedia fetch failed (soft-degrade): %s", exc)
        return None
    finally:
        if own:
            http.close()


def attach_wikipedia_explainer(
    case_id: str,
    title: str = DEFAULT_TITLE,
    *,
    graph: GraphClient | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch wiki summary and link as educational graph node. Never writes facts."""
    g = graph if graph is not None else get_graph_client()
    page = fetch_wikipedia_summary(title, client=client)
    if page is None:
        return {"status": "unavailable", "linked": False, "page": None}
    linked = link_wikipedia(
        g,
        case_id=case_id,
        title=page["title"],
        pageid=page["pageid"],
        url=page["url"],
        extract=page["extract"],
        related_titles=page.get("related_titles") or [],
    )
    return {"status": "ok" if linked else "graph_unavailable", "linked": linked, "page": page}
