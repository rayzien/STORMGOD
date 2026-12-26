"""
commands/search_command.py — Reliable Public Web Search Command for STORM GOD (Pure ASCII)
"""
import html
import math
import time
import urllib.parse
import requests

SEARCH_CACHE = {}
CACHE_TTL = 300  # 5 minutes
_SEARCH_HEADERS = {
    "User-Agent": "STORMGOD/7.0 (https://github.com/rayzien/STORMGOD)",
    "Accept": "application/json",
}


def perform_web_search(query):
    """
    Performs live web search via reliable public JSON APIs without anti-bot scraping:
      1. DuckDuckGo Instant Answer API
      2. Wikipedia OpenSearch API
      3. StackExchange Search API (for dev/programming queries fallback)
    Returns list of dicts: [{'title': str, 'link': str, 'snippet': str}]
    """
    query_clean = (query or "").strip()
    if not query_clean:
        return []

    cache_k = query_clean.lower()
    now = time.time()
    if cache_k in SEARCH_CACHE:
        cache_time, cached_results = SEARCH_CACHE[cache_k]
        if (now - cache_time) < CACHE_TTL:
            return cached_results

    results = []
    seen_links = set()

    def _add(title, link, snippet=""):
        t = html.unescape(str(title or "")).strip()
        l = str(link or "").strip()
        s = html.unescape(str(snippet or "")).strip()
        if t and l and l.startswith(("http://", "https://")) and l not in seen_links:
            seen_links.add(l)
            results.append({"title": t, "link": l, "snippet": s})

    # 1. DuckDuckGo Instant Answer JSON API
    try:
        r = requests.get(
            "https://api.duckduckgo.com/",
            params={"q": query_clean, "format": "json", "no_html": "1", "skip_disambig": "1"},
            headers=_SEARCH_HEADERS,
            timeout=8,
        )
        if r.status_code == 200:
            data = r.json() or {}
            if data.get("AbstractURL"):
                _add(data.get("Heading") or query_clean, data["AbstractURL"], data.get("AbstractText") or "")
            for topic in (data.get("RelatedTopics") or [])[:6]:
                if isinstance(topic, dict) and topic.get("FirstURL"):
                    txt = str(topic.get("Text") or "")
                    title = txt.split(" - ", 1)[0][:70] or query_clean
                    _add(title, topic["FirstURL"], txt)
    except Exception:
        pass

    # 2. Wikipedia OpenSearch API
    try:
        r = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "opensearch", "search": query_clean, "limit": 6, "format": "json"},
            headers=_SEARCH_HEADERS,
            timeout=8,
        )
        if r.status_code == 200:
            payload = r.json()
            if isinstance(payload, list) and len(payload) >= 4:
                titles, descs, links = payload[1], payload[2], payload[3]
                for idx, lnk in enumerate(links):
                    t = titles[idx] if idx < len(titles) else query_clean
                    d = descs[idx] if idx < len(descs) else ""
                    _add(t, lnk, d)
    except Exception:
        pass

    # 3. StackExchange public API fallback if still few hits
    if len(results) < 3:
        try:
            r = requests.get(
                "https://api.stackexchange.com/2.3/search/advanced",
                params={"order": "desc", "sort": "relevance", "q": query_clean, "site": "stackoverflow", "pagesize": 4},
                headers=_SEARCH_HEADERS,
                timeout=8,
            )
            if r.status_code == 200:
                for item in ((r.json() or {}).get("items") or []):
                    _add(item.get("title"), item.get("link"), f"Score: {item.get('score', 0)} | Answers: {item.get('answer_count', 0)}")
        except Exception:
            pass

    if results:
        if len(SEARCH_CACHE) >= 64:
            oldest = sorted(SEARCH_CACHE.items(), key=lambda kv: kv[1][0])[:24]
            for ok_k, _ in oldest:
                SEARCH_CACHE.pop(ok_k, None)
        SEARCH_CACHE[cache_k] = (now, results)
    return results


def handle_search(bot, token, channel_id, args, state):
    """
    Real-time web search command.
    Usage:
      .search <query> [page]
      .google <query> [page]
      .find <query> [page]
    """
    prefix = (state or {}).get("prefix", ".")
    query = ""
    page = 1

    if len(args) > 1:
        if len(args) > 2 and args[-1].isdigit():
            page = max(1, int(args[-1]))
            query = " ".join(args[1:-1]).strip()
        elif len(args) == 2 and args[1].isdigit():
            page = max(1, int(args[1]))
            query = ""
        else:
            query = " ".join(args[1:]).strip()

    if not query:
        lines = [
            "REAL-TIME WEB SEARCH ENGINE",
            "------------------------------------------",
            f"Syntax: {prefix}search <query> [page]",
            f"Example: {prefix}search python tutorial",
            f"Aliases: {prefix}google | {prefix}find | {prefix}web",
        ]
        return lines, "WEB SEARCH GUIDE", f"Usage: `{prefix}search <query> [page]`"

    results = perform_web_search(query)
    total_results = len(results)
    per_page = 3
    total_pages = max(1, math.ceil(total_results / per_page))
    page = max(1, min(page, total_pages))

    start_idx = (page - 1) * per_page
    page_items = results[start_idx:start_idx + per_page]

    lines = [
        f"Query: {query[:36]} | Results: {total_results}",
        f"Page: {page}/{total_pages}",
        "------------------------------------------",
    ]
    link_lines = []
    if not page_items:
        lines.append(f"No instant web matches found for '{query[:34]}'.")
        search_url = f"https://duckduckgo.com/?q={urllib.parse.quote(query)}"
        link_lines.append(f"Web Link: {search_url}")
    else:
        for idx, item in enumerate(page_items, start=start_idx + 1):
            lines.append(f"{idx}. {item['title'][:50]}")
            if item.get("snippet"):
                lines.append(f"   {item['snippet'][:52]}")
            link_lines.append(f"{idx}. {item['link']}")

    lines.append("------------------------------------------")
    lines.append(f"Page: {prefix}search {query[:24]} <page>")
    return lines, f"WEB SEARCH ({page}/{total_pages})", "\n".join(link_lines)
