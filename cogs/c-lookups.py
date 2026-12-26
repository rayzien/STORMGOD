"""
cogs/c-lookups.py — Live Quick & Web Lookups cog for STORM GOD.
Commands: .crypto, .stock, .weather, .define, .tz, .github, .reddit, .movie, .tv, .anime, .manga
"""

from datetime import datetime, timedelta, timezone
import html
import re
from urllib.parse import quote
import xml.etree.ElementTree as ET
import zoneinfo

import requests

from cogs._shared import DEFAULT_UA, ascii_clean, clamp_text
from utils import read_config

COG = {
    "name": "c-lookups",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "Live crypto, stocks, weather, dictionary, timezone, GitHub, Reddit, movie, TV, anime, and manga lookups.",
    "enabled": True,
}

_CRYPTO_ALIASES = {
    "btc": "bitcoin",
    "eth": "ethereum",
    "sol": "solana",
    "doge": "dogecoin",
    "xrp": "ripple",
    "ada": "cardano",
    "ltc": "litecoin",
    "bnb": "binancecoin",
    "ton": "the-open-network",
    "avax": "avalanche-2",
    "dot": "polkadot",
    "matic": "matic-network",
    "trx": "tron",
    "usdt": "tether",
    "usdc": "usd-coin",
}

_WMO_CODES = {
    0: "Clear Sky", 1: "Mainly Clear", 2: "Partly Cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime Fog", 51: "Light Drizzle", 53: "Drizzle", 55: "Dense Drizzle",
    61: "Light Rain", 63: "Rain", 65: "Heavy Rain", 71: "Light Snow", 73: "Snow", 75: "Heavy Snow",
    80: "Rain Showers", 95: "Thunderstorm",
}

_TZ_OFFSETS_MIN = {
    "UTC": 0, "GMT": 0, "Z": 0,
    "WET": 0, "WEST": 60, "BST": 60, "IST": 330,
    "CET": 60, "CEST": 120, "EET": 120, "EEST": 180,
    "GST": 240, "PKT": 300, "SGT": 480, "HKT": 480, "CST_CN": 480,
    "JST": 540, "KST": 540, "AEST": 600, "AEDT": 660, "NZST": 720,
    "EST": -300, "EDT": -240, "CST": -360, "CDT": -300,
    "MST": -420, "MDT": -360, "PST": -480, "PDT": -420, "BRT": -180,
    "AMERICA/NEW_YORK": -300, "AMERICA/CHICAGO": -360, "AMERICA/DENVER": -420,
    "AMERICA/LOS_ANGELES": -480, "EUROPE/LONDON": 0, "EUROPE/PARIS": 60,
    "EUROPE/BERLIN": 60, "ASIA/KOLKATA": 330, "ASIA/DUBAI": 240,
    "ASIA/SINGAPORE": 480, "ASIA/TOKYO": 540, "AUSTRALIA/SYDNEY": 600,
}


def _http_json(method: str, url: str, json_body=None, headers=None, timeout: int = 8):
    hdr = {"User-Agent": DEFAULT_UA}
    if isinstance(headers, dict):
        hdr.update(headers)
    try:
        if method.upper() == "POST":
            r = requests.post(url, json=json_body, headers=hdr, timeout=timeout)
        else:
            r = requests.get(url, headers=hdr, timeout=timeout)
        if r.status_code >= 400:
            return False, f"HTTP {r.status_code}"
        return True, r.json()
    except Exception as e:
        return False, str(e)


def _http_text(url: str, headers=None, timeout: int = 8):
    hdr = {"User-Agent": DEFAULT_UA}
    if isinstance(headers, dict):
        hdr.update(headers)
    try:
        r = requests.get(url, headers=hdr, timeout=timeout)
        if r.status_code >= 400:
            return False, f"HTTP {r.status_code}"
        return True, r.text
    except Exception as e:
        return False, str(e)


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", str(raw or ""))
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _resolve_tz(label: str):
    key = str(label or "UTC").strip()
    up = key.upper()
    m = re.fullmatch(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?", up)
    if m and (up.startswith("UTC") or up.startswith("GMT") or up[0] in "+-"):
        sign = 1 if m.group(1) == "+" else -1
        mins = sign * (int(m.group(2)) * 60 + int(m.group(3) or 0))
        return timezone(timedelta(minutes=mins)), f"UTC{m.group(1)}{int(m.group(2)):02d}:{int(m.group(3) or 0):02d}"
    try:
        return zoneinfo.ZoneInfo(key), key
    except Exception:
        pass
    if up in _TZ_OFFSETS_MIN:
        mins = _TZ_OFFSETS_MIN[up]
        return timezone(timedelta(minutes=mins)), up
    return None, key


def handle_crypto(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}crypto <coin|symbol> [fiat]"
        return [usage], "CRYPTO LOOKUP", usage
    cfg = read_config()
    raw_coin = ctx.args[1].strip().lower()
    fiat = (ctx.args[2].strip().lower() if len(ctx.args) > 2 else str(cfg.get("lookup_currency") or "usd").strip().lower()) or "usd"
    coin_id = _CRYPTO_ALIASES.get(raw_coin, raw_coin)

    url = f"https://api.coingecko.com/api/v3/simple/price?ids={quote(coin_id)}&vs_currencies={quote(fiat)}&include_24hr_change=true"
    ok, data = _http_json("GET", url)
    if ok and isinstance(data, dict) and coin_id not in data and raw_coin not in _CRYPTO_ALIASES:
        ok_s, s_data = _http_json("GET", f"https://api.coingecko.com/api/v3/search?query={quote(raw_coin)}")
        if ok_s and isinstance(s_data, dict) and (s_data.get("coins") or []):
            coin_id = s_data["coins"][0]["id"]
            ok, data = _http_json("GET", f"https://api.coingecko.com/api/v3/simple/price?ids={quote(coin_id)}&vs_currencies={quote(fiat)}&include_24hr_change=true")

    if not ok or not isinstance(data, dict) or coin_id not in data:
        return [f"Crypto not found: {raw_coin} ({data})"], "CRYPTO LOOKUP", f"Could not fetch price for `{raw_coin}`."

    info = data[coin_id]
    price = info.get(fiat)
    chg = info.get(f"{fiat}_24h_change")
    chg_str = f"{chg:+.2f}%" if isinstance(chg, (int, float)) else "N/A"
    price_str = f"{price:,.6f}".rstrip("0").rstrip(".") if isinstance(price, (int, float)) else str(price)
    lines = [
        f"Asset  : {coin_id.upper()} ({fiat.upper()})",
        f"Price  : {price_str} {fiat.upper()}",
        f"24h Chg: {chg_str}",
    ]
    return lines, f"CRYPTO: {coin_id.upper()}", f"**{coin_id.upper()}**: `{price_str} {fiat.upper()}` (24h: `{chg_str}`)"


def handle_stock(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}stock <ticker>"
        return [usage], "STOCK LOOKUP", usage
    sym = re.sub(r"[^A-Za-z0-9.\-^=]", "", ctx.args[1].upper())
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym)}?interval=1d&range=1d"
    ok, data = _http_json("GET", url, headers={"User-Agent": "Mozilla/5.0"})
    if not ok or not isinstance(data, dict):
        return [f"Stock lookup failed for {sym}: {data}"], "STOCK LOOKUP", f"Stock lookup failed for `{sym}`."
    res_list = ((data.get("chart") or {}).get("result") or [])
    if not res_list:
        return [f"No market data found for {sym}"], "STOCK LOOKUP", f"No stock found for `{sym}`."
    meta = res_list[0].get("meta") or {}
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    cur = meta.get("currency", "USD")
    exch = meta.get("exchangeName", "")
    pct = f"{((price - prev) / prev * 100):+.2f}%" if isinstance(price, (int, float)) and isinstance(prev, (int, float)) and prev else "N/A"
    lines = [
        f"Ticker  : {meta.get('symbol', sym)} ({exch})",
        f"Price   : {price} {cur}",
        f"PrevCls : {prev} {cur} ({pct})",
    ]
    return lines, f"STOCK: {meta.get('symbol', sym)}", f"**{meta.get('symbol', sym)}**: `{price} {cur}` ({pct})"


def handle_weather(ctx):
    city = " ".join(ctx.args[1:]).strip()
    if not city:
        usage = f"Usage: {ctx.prefix}weather <city>"
        return [usage], "WEATHER", usage
    cfg = read_config()
    unit_pref = str(cfg.get("lookup_temp_unit") or "c").strip().lower()
    use_f = unit_pref.startswith("f")

    ok_g, gdata = _http_json("GET", f"https://geocoding-api.open-meteo.com/v1/search?name={quote(city)}&count=1")
    results = (gdata.get("results") if isinstance(gdata, dict) else None) or []
    if not ok_g or not results:
        return [f"City not found: {ascii_clean(city)}"], "WEATHER", f"Location `{ascii_clean(city)}` not found."
    loc = results[0]
    lat, lon = loc["latitude"], loc["longitude"]
    unit_q = "&temperature_unit=fahrenheit" if use_f else ""
    ok_w, wdata = _http_json("GET", f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current_weather=true{unit_q}")
    cw = (wdata.get("current_weather") if isinstance(wdata, dict) else None) or {}
    if not ok_w or not cw:
        return [f"Weather unavailable for {city}"], "WEATHER", "Weather data unavailable."

    u_lbl = "F" if use_f else "C"
    cond = _WMO_CODES.get(cw.get("weathercode"), f"Code {cw.get('weathercode')}")
    place = ascii_clean(f"{loc.get('name', city)}, {loc.get('country', '')}".strip(", "))
    lines = [
        f"Location  : {place}",
        f"Condition : {cond}",
        f"Temp      : {cw.get('temperature')} {u_lbl}",
        f"Wind      : {cw.get('windspeed')} km/h",
    ]
    return lines, f"WEATHER: {place.upper()[:30]}", f"**{place}**: {cond}, `{cw.get('temperature')} {u_lbl}`, Wind `{cw.get('windspeed')} km/h`"


def handle_define(ctx):
    word = " ".join(ctx.args[1:]).strip()
    if not word:
        usage = f"Usage: {ctx.prefix}define <word>"
        return [usage], "DICTIONARY", usage
    ok, data = _http_json("GET", f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(word)}")
    if not ok or not isinstance(data, list) or not data:
        return [f"No definition found for '{ascii_clean(word)}'."], "DICTIONARY", f"No definition found for `{ascii_clean(word)}`."
    entry = data[0]
    meanings = entry.get("meanings") or []
    lines = [f"Word: {ascii_clean(entry.get('word', word))}"]
    first_def = ""
    for m in meanings[:3]:
        pos = m.get("partOfSpeech", "")
        defs = m.get("definitions") or []
        if defs:
            dtxt = ascii_clean(defs[0].get("definition", ""))
            if not first_def:
                first_def = f"({pos}) {dtxt}"
            lines.append(f"[{pos}] {clamp_text(dtxt, 86)}")
    return lines, f"DEFINE: {ascii_clean(word).upper()[:28]}", f"**{ascii_clean(entry.get('word', word))}**: {clamp_text(first_def, 300)}"


def handle_tz(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}tz <HH:MM|now> <from_tz> to <to_tz>"
        return [usage], "TIMEZONE CONVERTER", usage
    cfg = read_config()
    raw = " ".join(ctx.args[1:]).strip()
    # Accept "<time> <from> to <to>" or "<from> to <to>" (defaults time=now)
    tokens = raw.split()
    to_idx = next((i for i, t in enumerate(tokens) if t.lower() == "to"), -1)
    if to_idx != -1:
        left = tokens[:to_idx]
        right = " ".join(tokens[to_idx + 1 :]).strip() or str(cfg.get("lookup_default_tz") or "UTC")
    else:
        left = tokens
        right = str(cfg.get("lookup_default_tz") or "UTC")

    time_str = "now"
    from_label = "UTC"
    if len(left) >= 2 and (re.match(r"^\d{1,2}:\d{2}", left[0]) or left[0].lower() == "now"):
        time_str = left[0]
        from_label = " ".join(left[1:])
    elif len(left) == 1:
        from_label = left[0]
    else:
        from_label = " ".join(left)

    src_tz, src_name = _resolve_tz(from_label)
    dst_tz, dst_name = _resolve_tz(right)
    if src_tz is None or dst_tz is None:
        bad = src_name if src_tz is None else dst_name
        return [f"Unknown timezone: {bad}"], "TIMEZONE CONVERTER", f"Unknown timezone `{bad}`. Try UTC, EST, PST, IST, CET, JST, or America/New_York."

    now_src = datetime.now(src_tz)
    if time_str.lower() == "now":
        dt_src = now_src
    else:
        m = re.fullmatch(r"(\d{1,2}):(\d{2})(am|pm)?", time_str.strip().lower())
        if not m:
            return [f"Invalid time format: {time_str}. Use HH:MM or now."], "TIMEZONE CONVERTER", f"Invalid time `{time_str}`. Use `HH:MM` or `now`."
        hh, mm, ap = int(m.group(1)), int(m.group(2)), m.group(3)
        if ap == "pm" and hh < 12:
            hh += 12
        elif ap == "am" and hh == 12:
            hh = 0
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            return ["Invalid hour/minute values."], "TIMEZONE CONVERTER", "Hours must be 0-23, minutes 0-59."
        dt_src = now_src.replace(hour=hh, minute=mm, second=0, microsecond=0)

    dt_dst = dt_src.astimezone(dst_tz)
    lines = [
        f"From ({src_name}): {dt_src.strftime('%Y-%m-%d %H:%M %Z')}",
        f"To   ({dst_name}): {dt_dst.strftime('%Y-%m-%d %H:%M %Z')}",
    ]
    return lines, "TIMEZONE CONVERTER", f"`{dt_src.strftime('%H:%M')} {src_name}` -> `{dt_dst.strftime('%H:%M')} {dst_name}` ({dt_dst.strftime('%Y-%m-%d')})"


def handle_github(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}github <owner/repo>"
        return [usage], "GITHUB REPO STATS", usage
    slug = ctx.args[1].strip().strip("/")
    if slug.startswith("http"):
        m = re.search(r"github\.com/([^/]+/[^/?#]+)", slug)
        slug = m.group(1) if m else slug
    if "/" not in slug:
        usage = f"Specify owner/repo, e.g. {ctx.prefix}github python/cpython"
        return [usage], "GITHUB REPO STATS", usage
    owner, repo = slug.split("/", 1)
    ok, rdata = _http_json("GET", f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}")
    if not ok or not isinstance(rdata, dict) or "full_name" not in rdata:
        return [f"Repo not found: {slug} ({rdata})"], "GITHUB REPO STATS", f"GitHub repo `{slug}` lookup failed."
    ok_c, commits = _http_json("GET", f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}/commits?per_page=3")
    lines = [
        f"Repo     : {ascii_clean(rdata.get('full_name'))}",
        f"Stars    : {int(rdata.get('stargazers_count') or 0):,} | Forks: {int(rdata.get('forks_count') or 0):,}",
        f"Issues   : {int(rdata.get('open_issues_count') or 0):,} | Lang: {rdata.get('language') or 'N/A'}",
        f"Desc     : {clamp_text(rdata.get('description') or 'No description', 90)}",
    ]
    if ok_c and isinstance(commits, list):
        for c in commits[:3]:
            sha = str(c.get("sha") or "")[:7]
            msg = ((c.get("commit") or {}).get("message") or "").splitlines()[0]
            lines.append(f"Commit {sha}: {clamp_text(msg, 64)}")
    return lines, f"GITHUB: {ascii_clean(rdata['full_name']).upper()[:28]}", f"{rdata.get('html_url') or ''}\nStars: `{int(rdata.get('stargazers_count') or 0):,}` | Forks: `{int(rdata.get('forks_count') or 0):,}`"


def handle_reddit(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}reddit <subreddit> [top|hot|new]"
        return [usage], "SUBREDDIT TOP POSTS", usage
    sub = re.sub(r"[^A-Za-z0-9_]", "", re.sub(r"^/?r/", "", ctx.args[1].strip(), flags=re.I))
    sort = (ctx.args[2].lower() if len(ctx.args) > 2 else "top")
    if sort not in ("top", "hot", "new", "rising"):
        sort = "top"
    ok, data = _http_json("GET", f"https://www.reddit.com/r/{sub}/{sort}.json?t=day&limit=5", headers={"User-Agent": "StormGodFeedReader/1.0"})
    posts = []
    if ok and isinstance(data, dict):
        for child in ((data.get("data") or {}).get("children") or [])[:5]:
            d = child.get("data") or {}
            posts.append({
                "title": d.get("title", ""),
                "score": d.get("score", 0),
                "comments": d.get("num_comments", 0),
                "url": f"https://reddit.com{d.get('permalink', '')}" if d.get("permalink") else d.get("url", ""),
            })
    if not posts:
        ok_xml, xml_body = _http_text(f"https://www.reddit.com/r/{sub}/{sort}/.rss?t=day", headers={"User-Agent": "python:stormgod-feed:v1.0"})
        if ok_xml and xml_body and "<entry>" in xml_body:
            try:
                root = ET.fromstring(xml_body)
                ns = {"a": "http://www.w3.org/2005/Atom"}
                for ent in root.findall("a:entry", ns)[:5]:
                    title_el = ent.find("a:title", ns)
                    link_el = ent.find("a:link", ns)
                    posts.append({
                        "title": title_el.text if title_el is not None else "Untitled",
                        "score": "-",
                        "comments": "-",
                        "url": link_el.attrib.get("href", "") if link_el is not None else "",
                    })
            except Exception:
                pass
    if not posts:
        reason = data if not ok else "empty feed or rate-limited"
        return [f"Could not fetch posts from r/{sub}: {reason}"], "SUBREDDIT", f"Could not fetch r/{sub} ({reason})."
    lines = [f"{i}. {clamp_text(p['title'], 78)} (Score: {p['score']})" for i, p in enumerate(posts, 1)]
    links = "\n".join(f"{i}. {p['url']}" for i, p in enumerate(posts[:3], 1) if p["url"])
    return lines, f"R/{sub.upper()} ({sort.upper()})", links or clamp_text(posts[0]["title"], 180)


def handle_movie(ctx):
    title = " ".join(ctx.args[1:]).strip()
    if not title:
        usage = f"Usage: {ctx.prefix}movie <title>"
        return [usage], "MOVIE INFO", usage
    ok, data = _http_json("GET", f"https://itunes.apple.com/search?term={quote(title)}&media=movie&limit=1")
    results = (data.get("results") if isinstance(data, dict) else None) or []
    if ok and results:
        mv = results[0]
        rel = str(mv.get("releaseDate") or "")[:10]
        lines = [
            f"Title   : {ascii_clean(mv.get('trackName', title))}",
            f"Release : {rel} | Genre: {ascii_clean(mv.get('primaryGenreName', 'N/A'))}",
            f"Rating  : {ascii_clean(mv.get('contentAdvisoryRating', 'N/A'))}",
            f"Summary : {clamp_text(mv.get('longDescription') or mv.get('shortDescription') or '', 180)}",
        ]
        return lines, f"MOVIE: {ascii_clean(mv.get('trackName', title)).upper()[:28]}", mv.get("trackViewUrl") or lines[3]
    # Fallback Wikipedia REST summary
    ok_w, wdata = _http_json("GET", f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title)}")
    if ok_w and isinstance(wdata, dict) and wdata.get("extract"):
        lines = [
            f"Title   : {ascii_clean(wdata.get('title', title))}",
            f"Summary : {clamp_text(wdata.get('extract', ''), 200)}",
        ]
        return lines, f"MOVIE: {ascii_clean(wdata.get('title', title)).upper()[:28]}", ((wdata.get("content_urls") or {}).get("desktop") or {}).get("page", lines[1])
    return [f"Movie not found: {ascii_clean(title)}"], "MOVIE INFO", f"Movie `{ascii_clean(title)}` not found."


def handle_tv(ctx):
    title = " ".join(ctx.args[1:]).strip()
    if not title:
        usage = f"Usage: {ctx.prefix}tv <show title>"
        return [usage], "TV SHOW INFO", usage
    ok, data = _http_json("GET", f"https://api.tvmaze.com/singlesearch/shows?q={quote(title)}")
    if not ok or not isinstance(data, dict) or "name" not in data:
        return [f"TV show not found: {ascii_clean(title)}"], "TV SHOW INFO", f"TV show `{ascii_clean(title)}` not found."
    rating = ((data.get("rating") or {}).get("average")) or "N/A"
    genres = ", ".join(data.get("genres") or []) or "N/A"
    summary = _strip_html(data.get("summary") or "")
    lines = [
        f"Title    : {ascii_clean(data.get('name'))}",
        f"Rating   : {rating}/10 | Status: {data.get('status')} | Premiered: {data.get('premiered')}",
        f"Genres   : {ascii_clean(genres)}",
        f"Synopsis : {clamp_text(summary, 180)}",
    ]
    return lines, f"TV SHOW: {ascii_clean(data['name']).upper()[:28]}", data.get("url") or lines[3]


def _query_anilist(title: str, media_type: str):
    q = (
        "query ($s: String, $t: MediaType) { Media(search: $s, type: $t) { "
        "title { romaji english } episodes chapters averageScore status description(asHtml: false) siteUrl } }"
    )
    ok, data = _http_json("POST", "https://graphql.anilist.co", json_body={"query": q, "variables": {"s": title, "t": media_type}})
    media = (((data or {}).get("data") or {}).get("Media")) if ok and isinstance(data, dict) else None
    if media:
        t_obj = media.get("title") or {}
        disp = ascii_clean(t_obj.get("english") or t_obj.get("romaji") or title)
        count_lbl = f"Episodes: {media.get('episodes') or 'N/A'}" if media_type == "ANIME" else f"Chapters: {media.get('chapters') or 'N/A'}"
        lines = [
            f"Title  : {disp}",
            f"Score  : {media.get('averageScore') or 'N/A'}/100 | Status: {media.get('status')} | {count_lbl}",
            f"Summary: {clamp_text(_strip_html(media.get('description') or ''), 180)}",
        ]
        return lines, f"{media_type}: {disp.upper()[:28]}", media.get("siteUrl") or lines[2]
    # Kitsu fallback
    ep = "anime" if media_type == "ANIME" else "manga"
    ok_k, kdata = _http_json("GET", f"https://kitsu.io/api/edge/{ep}?filter[text]={quote(title)}&page[limit]=1")
    arr = (kdata.get("data") if isinstance(kdata, dict) else None) or []
    if ok_k and arr:
        attr = arr[0].get("attributes") or {}
        disp = ascii_clean(attr.get("canonicalTitle") or title)
        cnt = attr.get("episodeCount") if media_type == "ANIME" else attr.get("chapterCount")
        lines = [
            f"Title  : {disp}",
            f"Score  : {attr.get('averageRating') or 'N/A'}% | Status: {attr.get('status')} | Count: {cnt or 'N/A'}",
            f"Summary: {clamp_text(attr.get('synopsis') or '', 180)}",
        ]
        return lines, f"{media_type}: {disp.upper()[:28]}", f"https://kitsu.io/{ep}/{arr[0].get('id')}"
    return [f"{media_type.title()} not found: {ascii_clean(title)}"], f"{media_type} LOOKUP", f"No {media_type.lower()} match for `{ascii_clean(title)}`."


def handle_anime(ctx):
    title = " ".join(ctx.args[1:]).strip()
    if not title:
        usage = f"Usage: {ctx.prefix}anime <title>"
        return [usage], "ANIME LOOKUP", usage
    return _query_anilist(title, "ANIME")


def handle_manga(ctx):
    title = " ".join(ctx.args[1:]).strip()
    if not title:
        usage = f"Usage: {ctx.prefix}manga <title>"
        return [usage], "MANGA LOOKUP", usage
    return _query_anilist(title, "MANGA")


def setup(registry):
    registry.register_command("crypto", handle_crypto, aliases=["coin", "price"], desc="Fetch live crypto price via CoinGecko.", usage=".crypto <coin> [fiat]", category="modular")
    registry.register_command("stock", handle_stock, aliases=["ticker", "quote"], desc="Fetch live stock quote via Yahoo Finance.", usage=".stock <ticker>", category="modular")
    registry.register_command("weather", handle_weather, aliases=["wttr"], desc="Fetch live weather for any city via Open-Meteo.", usage=".weather <city>", category="modular")
    registry.register_command("define", handle_define, aliases=["dict", "meaning"], desc="Fetch English dictionary definition.", usage=".define <word>", category="modular")
    registry.register_command("tz", handle_tz, aliases=["timezone", "timeconv"], desc="Convert time across time zones.", usage=".tz <HH:MM|now> <from_tz> to <to_tz>", category="modular")
    registry.register_command("github", handle_github, aliases=["gh", "repo"], desc="Fetch GitHub repo stats and recent commits.", usage=".github <owner/repo>", category="modular")
    registry.register_command("reddit", handle_reddit, aliases=["sub"], desc="Pull top/hot posts from a subreddit.", usage=".reddit <subreddit> [top|hot|new]", category="modular")
    registry.register_command("movie", handle_movie, aliases=["film"], desc="Search movie release info and synopsis.", usage=".movie <title>", category="modular")
    registry.register_command("tv", handle_tv, aliases=["show", "series"], desc="Fetch TV show ratings and synopsis via TVMaze.", usage=".tv <title>", category="modular")
    registry.register_command("anime", handle_anime, desc="Search AniList/Kitsu for anime info.", usage=".anime <title>", category="modular")
    registry.register_command("manga", handle_manga, desc="Search AniList/Kitsu for manga info.", usage=".manga <title>", category="modular")
