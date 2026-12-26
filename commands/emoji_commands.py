"""
commands/emoji_commands.py — Nitro-Free Custom Emoji Manager for STORM GOD (Per-Token Isolated)
"""
import hashlib
import math
import threading
import time

from utils import discord_http_request, extract_guilds_from_session, get_registered_discord_bot, is_safe_rest_mode, normalize_token
import utils

EMOJI_CACHE = {}  # tok_hash -> {guild_id: [emoji_dict, ...]}
_EMOJI_META = {}  # tok_hash -> {"ts": float, "guild_names": {gid: name}}
_EMOJI_LOCK = threading.RLock()
_CACHE_TTL = 180.0
_MAX_REST_EMOJI_GUILDS = 25
_EMOJI_SCAN_DEADLINE_SEC = 25.0
_EMOJI_PACE_SEC = 0.55


def _tok_cache_key(token):
    norm = normalize_token(token or "")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16] if norm else "_anon"


def _normalize_emoji_items(emojis):
    result = []
    for e in emojis or []:
        if not isinstance(e, dict):
            continue
        eid = str(e.get("id") or "")
        ename = str(e.get("name") or "")
        if not eid or not ename:
            continue
        animated = bool(e.get("animated", False))
        ext = "gif" if animated else "png"
        url = f"https://cdn.discordapp.com/emojis/{eid}.{ext}?size=128"
        result.append({"id": eid, "name": ename, "animated": animated, "url": url})
    return result


def _gateway_emojis_by_guild(token):
    reg_bot = get_registered_discord_bot(token)
    if reg_bot is None:
        return {}
    gw_guilds = extract_guilds_from_session(getattr(getattr(reg_bot, "gateway", None), "session", None))
    out = {}
    for g in gw_guilds:
        gid = str(g.get("id") or "")
        em = g.get("emojis") or []
        if gid and isinstance(em, list) and em:
            out[gid] = _normalize_emoji_items(em)
    return out


def _fetch_guild_emojis_with_status(token, guild_id):
    gw_map = _gateway_emojis_by_guild(token)
    if str(guild_id) in gw_map:
        return 200, gw_map[str(guild_id)]
    try:
        r = discord_http_request(
            "GET",
            f"https://discord.com/api/v9/guilds/{guild_id}/emojis",
            token,
            content_type=None,
            respect_cooldown=True,
            max_wait=4.0,
            respect_circuit=True,
            timeout=10,
        )
        st = int(getattr(r, "status_code", 0) or 0)
        if st == 200:
            return 200, _normalize_emoji_items(r.json())
        return st, []
    except Exception:
        return 0, []


def _fetch_guild_emojis(token, guild_id):
    _, items = _fetch_guild_emojis_with_status(token, guild_id)
    return items


def _get_user_guilds(token):
    reg_bot = get_registered_discord_bot(token)
    if reg_bot is not None:
        gw_guilds = extract_guilds_from_session(getattr(getattr(reg_bot, "gateway", None), "session", None))
        if gw_guilds:
            return gw_guilds
    try:
        r = discord_http_request(
            "GET",
            "https://discord.com/api/v9/users/@me/guilds",
            token,
            content_type=None,
            respect_cooldown=True,
            max_wait=4.0,
            respect_circuit=True,
            timeout=10,
        )
        if r.status_code == 200:
            return r.json() or []
    except Exception:
        pass
    return []


def _build_full_cache(token, force_refresh=False):
    tok_k = _tok_cache_key(token)
    now = time.time()
    with _EMOJI_LOCK:
        existing = EMOJI_CACHE.get(tok_k)
        meta = _EMOJI_META.get(tok_k) or {}
        if existing and not force_refresh and (now - float(meta.get("ts") or 0.0)) < _CACHE_TTL:
            return {gid: list(items) for gid, items in existing.items()}

    # 1. Prefer zero-REST emojis straight from Gateway READY session
    gw_map = _gateway_emojis_by_guild(token)
    if gw_map:
        with _EMOJI_LOCK:
            EMOJI_CACHE[tok_k] = gw_map
            _EMOJI_META[tok_k] = {"ts": time.time()}
            return {gid: list(items) for gid, items in gw_map.items()}

    # Safe Mode blocks multi-guild REST emoji crawling while live Gateway runtime is active without emojis
    reg_bot = get_registered_discord_bot(token)
    if reg_bot is not None and is_safe_rest_mode(runtime_active=True):
        with _EMOJI_LOCK:
            existing = EMOJI_CACHE.get(tok_k) or {}
            return {gid: list(items) for gid, items in existing.items()}

    guilds = _get_user_guilds(token)
    if not guilds:
        with _EMOJI_LOCK:
            existing = EMOJI_CACHE.get(tok_k)
            if existing:
                return {gid: list(items) for gid, items in existing.items()}
        return {}

    new_map = {}
    deadline = time.monotonic() + _EMOJI_SCAN_DEADLINE_SEC
    scanned = 0
    aborted = False
    for idx, g in enumerate(guilds[:_MAX_REST_EMOJI_GUILDS]):
        if time.monotonic() >= deadline:
            break
        gid = str(g.get("id") or "")
        if not gid:
            continue
        st, items = _fetch_guild_emojis_with_status(token, gid)
        if st in (401, 403):
            aborted = True
            break
        if st == 429:
            aborted = True
            break
        if st == 200:
            new_map[gid] = items
        scanned += 1
        if idx + 1 < min(len(guilds), _MAX_REST_EMOJI_GUILDS) and (len(guilds) > 1):
            remaining = deadline - time.monotonic()
            if remaining <= _EMOJI_PACE_SEC:
                break
            time.sleep(_EMOJI_PACE_SEC)

    if aborted and not new_map:
        with _EMOJI_LOCK:
            existing = EMOJI_CACHE.get(tok_k) or {}
            return {gid: list(items) for gid, items in existing.items()}

    with _EMOJI_LOCK:
        EMOJI_CACHE[tok_k] = new_map
        _EMOJI_META[tok_k] = {"ts": time.time()}
        return {gid: list(items) for gid, items in new_map.items()}


def _search_all_emojis(token, query):
    tok_k = _tok_cache_key(token)
    with _EMOJI_LOCK:
        bucket = EMOJI_CACHE.get(tok_k) or {}
    if not bucket:
        bucket = _build_full_cache(token)

    q = (query or "").lower().strip()
    exact = []
    partial = []
    for emojis in bucket.values():
        for e in emojis:
            if e["name"].lower() == q:
                exact.append(e)
            elif q in e["name"].lower():
                partial.append(e)
    return exact + partial


def _send_emoji_url(bot, token, channel_id, url):
    if bot is not None:
        try:
            resp = bot.sendMessage(channel_id, url)
            st = getattr(resp, "status_code", None)
            if st is None or st in (200, 201):
                return True
        except Exception:
            pass
    return bool(utils.send_text_to_discord(token, channel_id, url))


def handle_emoji_send(bot, token, channel_id, args, guild_id=None):
    """
    Usage:
      .e <emoji_name>      -> Sends emoji image URL
      .e <number>          -> Sends emoji # from current server
    """
    if len(args) < 2:
        lines = [
            "EMOJI MANAGER (NO NITRO NEEDED)",
            "------------------------------------------",
            "Syntax:",
            "  .e <name>     -> Send emoji by name",
            "  .e <number>   -> Send server emoji by #",
            "  .efind [num]  -> List server emojis",
            "  .elist [page] -> Browse all emojis",
            "  .esearch <q>  -> Search across servers",
        ]
        return lines, "EMOJI USAGE", ""

    query = " ".join(args[1:]).strip()
    tok_k = _tok_cache_key(token)

    if query.isdigit() and guild_id:
        idx = int(query) - 1
        with _EMOJI_LOCK:
            bucket = EMOJI_CACHE.setdefault(tok_k, {})
            emojis = bucket.get(guild_id)
        if emojis is None:
            emojis = _fetch_guild_emojis(token, guild_id)
            with _EMOJI_LOCK:
                EMOJI_CACHE.setdefault(tok_k, {})[guild_id] = emojis

        if 0 <= idx < len(emojis):
            emoji = emojis[idx]
            if _send_emoji_url(bot, token, channel_id, emoji["url"]):
                return None, None, None
            return ["Failed to deliver emoji URL to Discord."], "EMOJI SEND FAILED", ""
        return [f"Emoji #{query} not found (Server has {len(emojis)} emojis)."], "NOT FOUND", ""

    matches = _search_all_emojis(token, query)
    if not matches:
        matches = _build_full_cache(token, force_refresh=True) and _search_all_emojis(token, query)

    if not matches:
        return [f"No custom emoji matching '{query}' found across your servers."], "EMOJI NOT FOUND", ""

    emoji = matches[0]
    if _send_emoji_url(bot, token, channel_id, emoji["url"]):
        return None, None, None
    return [f"Failed to send emoji :{emoji['name']}: URL."], "EMOJI SEND FAILED", ""


def handle_emoji_find(bot, token, channel_id, args, guild_id):
    """Usage: .efind [number]"""
    if not guild_id:
        return ["No server context (DMs have no custom server emojis)."], "ERROR", ""

    tok_k = _tok_cache_key(token)
    with _EMOJI_LOCK:
        emojis = (EMOJI_CACHE.get(tok_k) or {}).get(guild_id)
    if emojis is None or (len(args) > 1 and args[1].lower() == "refresh"):
        emojis = _fetch_guild_emojis(token, guild_id)
        with _EMOJI_LOCK:
            EMOJI_CACHE.setdefault(tok_k, {})[guild_id] = emojis

    if not emojis:
        return ["This server has 0 custom emojis."], "NO EMOJIS", ""

    if len(args) > 1 and args[1].isdigit():
        idx = int(args[1]) - 1
        if 0 <= idx < len(emojis):
            emoji = emojis[idx]
            if _send_emoji_url(bot, token, channel_id, emoji["url"]):
                return None, None, None
            return ["Failed to send selected emoji."], "EMOJI SEND FAILED", ""
        return [f"Invalid #! Choose 1-{len(emojis)}."], "OUT OF RANGE", ""

    lines = [f"Server Emojis: {len(emojis)}", "------------------------------------------"]
    for i, e in enumerate(emojis[:30], 1):
        anim = "[GIF]" if e["animated"] else "[IMG]"
        lines.append(f"{i:>2}. :{e['name']}: {anim}")
    if len(emojis) > 30:
        lines.append(f"... +{len(emojis) - 30} more (use .esearch <name>)")
    lines.append("------------------------------------------")
    lines.append("Send: .e <number> or .efind <number>")
    return lines, f"SERVER EMOJIS ({len(emojis)})", ""


def handle_emoji_list(bot, token, channel_id, args):
    """Usage: .elist [page | refresh]"""
    force_ref = len(args) > 1 and args[1].lower() == "refresh"
    bucket = _build_full_cache(token, force_refresh=force_ref)

    all_emojis = []
    for gid, emojis in bucket.items():
        for e in emojis:
            all_emojis.append((gid, e))

    if not all_emojis:
        return ["No custom emojis found across any of your servers."], "NO EMOJIS", ""

    per_page = 12
    total_pages = max(1, math.ceil(len(all_emojis) / per_page))
    page = 1
    if len(args) > 1 and args[1].isdigit():
        page = max(1, min(int(args[1]), total_pages))

    start = (page - 1) * per_page
    chunk = all_emojis[start:start + per_page]

    lines = [
        f"Total: {len(all_emojis)} emojis across {len(bucket)} servers",
        f"Page {page}/{total_pages}",
        "------------------------------------------",
    ]
    for i, (gid, e) in enumerate(chunk, start=start + 1):
        anim = "[GIF]" if e["animated"] else "[PNG]"
        lines.append(f"{i:>3}. :{e['name']}: {anim}")
    lines.append("------------------------------------------")
    lines.append(f"Send: .e <name> | Next: .elist {min(total_pages, page + 1)}")
    return lines, f"ALL EMOJIS (PAGE {page}/{total_pages})", ""


def handle_emoji_search(bot, token, channel_id, args):
    """Usage: .esearch <query>"""
    if len(args) < 2:
        return ["Usage: .esearch <query>"], "EMOJI SEARCH", ""

    query = " ".join(args[1:]).strip()
    matches = _search_all_emojis(token, query)
    if not matches:
        _build_full_cache(token, force_refresh=True)
        matches = _search_all_emojis(token, query)

    if not matches:
        return [f"No emojis matching '{query}' found."], "SEARCH EMPTY", ""

    lines = [f"Matches for '{query}': {len(matches)}", "------------------------------------------"]
    for i, e in enumerate(matches[:15], 1):
        anim = "[GIF]" if e["animated"] else "[IMG]"
        lines.append(f"{i:>2}. :{e['name']}: {anim}")
    if len(matches) > 15:
        lines.append(f"... and {len(matches) - 15} more.")
    lines.append("------------------------------------------")
    lines.append("Send any: .e <emoji_name>")
    return lines, f"EMOJI SEARCH: {query[:24].upper()}", ""
