"""
External Data Lookup Tool (v4)
==============================
Provides the agent with supplementary context from open, key-free sources:

  1. Wikipedia REST API — page summaries for company/industry context
  2. Wikidata SPARQL — structured financial data (market cap, employees, etc.)

No API keys required. Rate-limited to be a good citizen.
"""

import logging
import re
import httpx
from typing import Optional

from config.settings import settings

logger = logging.getLogger(__name__)

_TIMEOUT = 10.0  # seconds — external lookups should be fast or skipped
_USER_AGENT = "FinancialSQLAgent/4.0 (research-bot; educational)"


def lookup_wikipedia(query: str) -> dict:
    """
    Fetch a Wikipedia page summary for a search term.

    Uses the Wikipedia REST API (no key needed).
    Returns: {"title", "summary", "url", "source"} or {"error"}.
    """
    # Clean query for URL
    search_term = re.sub(r"[^\w\s-]", "", query).strip().replace(" ", "_")

    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            # First try direct page lookup
            url = f"{settings.WIKIPEDIA_API_URL}/{search_term}"
            response = client.get(
                url,
                headers={"User-Agent": _USER_AGENT},
            )

            if response.status_code == 404:
                # Fall back to search API
                search_url = (
                    "https://en.wikipedia.org/w/api.php"
                    f"?action=query&list=search&srsearch={query}"
                    "&format=json&srlimit=1"
                )
                search_resp = client.get(
                    search_url,
                    headers={"User-Agent": _USER_AGENT},
                )
                search_resp.raise_for_status()
                results = search_resp.json().get("query", {}).get("search", [])
                if not results:
                    return {"error": f"No Wikipedia article found for '{query}'"}

                # Fetch the top result
                title = results[0]["title"].replace(" ", "_")
                url = f"{settings.WIKIPEDIA_API_URL}/{title}"
                response = client.get(
                    url,
                    headers={"User-Agent": _USER_AGENT},
                )

            response.raise_for_status()
            data = response.json()

            return {
                "title": data.get("title", ""),
                "summary": data.get("extract", "")[:800],
                "url": data.get("content_urls", {}).get("desktop", {}).get("page", ""),
                "source": "wikipedia",
            }

    except httpx.TimeoutException:
        logger.warning(f"Wikipedia lookup timed out for: {query}")
        return {"error": f"Wikipedia lookup timed out for '{query}'"}
    except Exception as exc:
        logger.warning(f"Wikipedia lookup failed: {exc}")
        return {"error": f"Wikipedia lookup failed: {str(exc)[:100]}"}


def lookup_wikidata(query: str, lookup_type: str = "company") -> dict:
    """
    Query Wikidata SPARQL for structured financial data.

    Supports:
      - company: basic info (inception, employees, industry, HQ location)
      - industry: description and key players
      - term: financial term definition

    No API key required.
    """
    sparql_query = _build_sparql(query, lookup_type)
    if not sparql_query:
        return {"error": f"Unsupported lookup type: {lookup_type}"}

    try:
        with httpx.Client(timeout=_TIMEOUT) as client:
            response = client.get(
                settings.WIKIDATA_SPARQL_URL,
                params={"query": sparql_query, "format": "json"},
                headers={
                    "User-Agent": _USER_AGENT,
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
            data = response.json()

            results = data.get("results", {}).get("bindings", [])
            if not results:
                return {"error": f"No Wikidata results for '{query}'"}

            # Format results
            formatted = []
            for r in results[:5]:  # cap at 5 results
                item = {}
                for key, val in r.items():
                    item[key] = val.get("value", "")
                formatted.append(item)

            return {
                "results": formatted,
                "count": len(formatted),
                "source": "wikidata",
                "query_type": lookup_type,
            }

    except httpx.TimeoutException:
        logger.warning(f"Wikidata lookup timed out for: {query}")
        return {"error": f"Wikidata lookup timed out for '{query}'"}
    except Exception as exc:
        logger.warning(f"Wikidata lookup failed: {exc}")
        return {"error": f"Wikidata lookup failed: {str(exc)[:100]}"}


def lookup_external(action_input: dict) -> dict:
    """
    Unified entry point for external data lookups.
    Called by the orchestrator's tool dispatch.

    Args:
        action_input: {"query": "search term", "type": "company|industry|term"}

    Returns:
        Combined results from Wikipedia + Wikidata.
    """
    query = action_input.get("query", "")
    lookup_type = action_input.get("type", "company")

    if not query:
        return {"summary": "No query provided for external lookup.", "error": "empty_query"}

    # Fetch from both sources in parallel-ish (sequential for simplicity)
    wiki_result = lookup_wikipedia(query)
    wikidata_result = lookup_wikidata(query, lookup_type)

    # Build combined summary
    parts = []
    if wiki_result.get("summary"):
        parts.append(f"Wikipedia: {wiki_result['summary']}")
    if wikidata_result.get("results"):
        facts = []
        for item in wikidata_result["results"][:3]:
            fact_parts = [f"{k}: {v}" for k, v in item.items() if v and k != "item"]
            if fact_parts:
                facts.append("; ".join(fact_parts))
        if facts:
            parts.append(f"Wikidata facts: {' | '.join(facts)}")

    summary = " — ".join(parts) if parts else f"No external data found for '{query}'."

    return {
        "summary": summary[:1000],
        "wikipedia": wiki_result,
        "wikidata": wikidata_result,
        "source": "external",
    }


# ── SPARQL query builders ────────────────────────────────────────────────────

def _build_sparql(query: str, lookup_type: str) -> Optional[str]:
    """Build a SPARQL query for Wikidata based on lookup type."""
    escaped = query.replace('"', '\\"')

    if lookup_type == "company":
        return f"""
        SELECT ?item ?itemLabel ?industryLabel ?countryLabel ?inception ?employees WHERE {{
          ?item wdt:P31/wdt:P279* wd:Q4830453 .
          ?item rdfs:label ?label .
          FILTER(CONTAINS(LCASE(?label), LCASE("{escaped}")))
          FILTER(LANG(?label) = "en")
          OPTIONAL {{ ?item wdt:P452 ?industry . }}
          OPTIONAL {{ ?item wdt:P17 ?country . }}
          OPTIONAL {{ ?item wdt:P571 ?inception . }}
          OPTIONAL {{ ?item wdt:P1128 ?employees . }}
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en" . }}
        }}
        LIMIT 5
        """

    elif lookup_type == "industry":
        return f"""
        SELECT ?item ?itemLabel ?itemDescription WHERE {{
          ?item wdt:P31/wdt:P279* wd:Q8148 .
          ?item rdfs:label ?label .
          FILTER(CONTAINS(LCASE(?label), LCASE("{escaped}")))
          FILTER(LANG(?label) = "en")
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en" . }}
        }}
        LIMIT 5
        """

    elif lookup_type == "term":
        return f"""
        SELECT ?item ?itemLabel ?itemDescription WHERE {{
          ?item rdfs:label ?label .
          FILTER(CONTAINS(LCASE(?label), LCASE("{escaped}")))
          FILTER(LANG(?label) = "en")
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en" . }}
        }}
        LIMIT 3
        """

    return None
