"""
cogs/suser.py — Plug-and-play Discord User Finder Cog for STORM GOD.

Search for a user by username, display name, or nickname in a single server
(by server ID or `this`) or across all servers your account is in.

Commands:
  .suser <server_id> <name>   Search inside one server
  .suser this <name>          Search inside the current server
  .suser all <name>           Search across all servers (runs in background)
  .suser n | p                Turn pages of the last search result
"""
import hashlib
import math
import random
import re
import threading
import time
import uuid

import requests

from commands.media_engine import _send_temp_card

COG = {
    "name": "suser",
    "version": "1.1.0",
    "author": "stormgod",
    "description": "Search users by username/display name gently in background (.suser)",
    "enabled": True,
}

# Per-(channel_id, author_id) last search session cache
SUSER_SESSIONS = {}

PER_PAGE = 8
MAX_GUILDS_SCAN = 100
REQUEST_TIMEOUT = 10
API_BASE = "https://discord.com/api/v9"

# Gentle rate-limit & token-protection constants
GUILD_PACE_RANGE = (0.9, 1.45)
CACHE_TTL_SECONDS = 300.0
QUERY_CACHE_TTL_SECONDS = 120.0
OP8_COOLDOWN_SECONDS = 15.0

_CACHE_LOCK = threading.RLock()
_GUILDS_CACHE = {}        # tok_hash -> (ts, guilds_list)
_CONTACTS_CACHE = {}      # tok_hash -> (ts, relationships_list, dm_channels_list)
_SEEN_MEMBERS_CACHE = {}  # tok_hash -> (ts, {uid: {"user": dict, "servers": {(gid, gname): nick}}})
_QUERY_CACHE = {}         # (tok_hash, scope, q_low) -> (ts, results_list)
_REST_403_GUILDS = {}     # (tok_hash, gid) -> ts (REST /members-search blocked; prefer Gateway OP 8)
_INCOMPLETE_SCANS = set() # tok_hash marked when REST returned 202/429/error during a scan

_JOBS_LOCK = threading.RLock()
_JOBS = {}                # job_id -> job state dict
_ACTIVE_CANCEL_BY_TOK = {}  # tok_hash -> threading.Event
_TOKEN_SCAN_LOCKS = {}    # tok_hash -> threading.Lock (serializes all REST scans per token)


def _tok_key(token):
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()[:16]


def _get_scan_lock(tok_hash):
    with _JOBS_LOCK:
        lock = _TOKEN_SCAN_LOCKS.get(tok_hash)
        if lock is None:
            lock = threading.Lock()
            _TOKEN_SCAN_LOCKS[tok_hash] = lock
        return lock


def clear_search_caches():
    """Clears cached guilds, contacts, members, query results, and cancels active jobs."""
    with _JOBS_LOCK:
        for ev in _ACTIVE_CANCEL_BY_TOK.values():
            ev.set()
        _ACTIVE_CANCEL_BY_TOK.clear()
        _JOBS.clear()
    with _CACHE_LOCK:
        _GUILDS_CACHE.clear()
        _CONTACTS_CACHE.clear()
        _SEEN_MEMBERS_CACHE.clear()
        _QUERY_CACHE.clear()
        _REST_403_GUILDS.clear()
        _INCOMPLETE_SCANS.clear()


def _trim(text, limit):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)] + "..."


def _headers(token):
    from utils import discord_api_headers
    return discord_api_headers(token, content_type=None)


def _respect_rate_limit_headers(resp, cancel_event=None):
    """Pauses gently if Discord reports bucket remaining=0."""
    try:
        hdrs = getattr(resp, "headers", None) or {}
        rem = hdrs.get("X-RateLimit-Remaining")
        if rem is not None and str(rem).strip() == "0":
            reset_after = float(hdrs.get("X-RateLimit-Reset-After") or 1.2)
            delay = min(max(reset_after + 0.25, 0.5), 12.0)
            if cancel_event is not None:
                cancel_event.wait(delay)
            else:
                time.sleep(delay)
    except Exception:
        pass


def _build_avatar_url(uid, avatar_hash):
    uid_str = str(uid or "")
    av = str(avatar_hash or "")
    if uid_str and av:
        ext = "gif" if av.startswith("a_") else "png"
        return f"https://cdn.discordapp.com/avatars/{uid_str}/{av}.{ext}?size=128"
    if uid_str.isdigit():
        return f"https://cdn.discordapp.com/embed/avatars/{(int(uid_str) >> 22) % 6}.png"
    return "https://cdn.discordapp.com/embed/avatars/0.png"


def _api_get(url, token, params=None, retries=1, cancel_event=None):
    from utils import discord_http_request
    headers = _headers(token)
    for attempt in range(retries + 1):
        if cancel_event is not None and cancel_event.is_set():
            return None, 0, "Cancelled"
        try:
            r = discord_http_request("GET", url, token, headers=headers, content_type=None, params=params, timeout=REQUEST_TIMEOUT)
        except Exception as e:
            return None, 0, str(e)

        if r.status_code == 429 and attempt < retries:
            try:
                wait = float(r.json().get("retry_after", 2.0))
            except Exception:
                wait = 2.0
            delay = min(max(wait + 0.6, 1.0), 12.0)
            if cancel_event is not None:
                if cancel_event.wait(delay):
                    return None, 0, "Cancelled"
            else:
                time.sleep(delay)
            continue

        _respect_rate_limit_headers(r, cancel_event=cancel_event)

        if r.status_code == 200:
            try:
                return r.json(), 200, ""
            except Exception as e:
                return None, 200, f"Invalid JSON: {e}"

        return None, r.status_code, r.text[:160]
    return None, 429, "Rate limited"


def _api_post(url, token, json_body, retries=1, cancel_event=None):
    from utils import discord_http_request
    headers = _headers(token)
    headers["Content-Type"] = "application/json"
    for attempt in range(retries + 1):
        if cancel_event is not None and cancel_event.is_set():
            return None, 0, "Cancelled"
        try:
            r = discord_http_request("POST", url, token, headers=headers, content_type="application/json", json=json_body, timeout=REQUEST_TIMEOUT)
        except Exception as e:
            return None, 0, str(e)

        if r.status_code in (202, 429) and attempt < retries:
            try:
                wait = float((r.json() or {}).get("retry_after", 1.8))
            except Exception:
                wait = 1.8
            delay = min(max(wait + 0.5, 0.8), 20.0)
            if cancel_event is not None:
                if cancel_event.wait(delay):
                    return None, 0, "Cancelled"
            else:
                time.sleep(delay)
            continue

        _respect_rate_limit_headers(r, cancel_event=cancel_event)

        if r.status_code == 200:
            try:
                return r.json(), 200, ""
            except Exception as e:
                return None, 200, f"Invalid JSON: {e}"

        return None, r.status_code, r.text[:160]
    return None, 429, "Rate limited"


def _extract_members_from_payload(data):
    if isinstance(data, list):
        return [m for m in data if isinstance(m, dict)]
    if isinstance(data, dict):
        raw_list = data.get("members") or []
        out = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            member = item.get("member") if isinstance(item.get("member"), dict) else item
            if isinstance(member, dict) and member.get("user"):
                out.append(member)
        return out
    return []


def _fetch_guilds(token, force_refresh=False):
    from utils import extract_guilds_from_session, get_registered_discord_bot
    tok_h = _tok_key(token)
    now = time.time()
    bot = get_registered_discord_bot(token)
    if bot is not None:
        gw_guilds = extract_guilds_from_session(getattr(getattr(bot, "gateway", None), "session", None))
        if gw_guilds:
            guilds = [{"id": str(g["id"]), "name": g.get("name") or "Unknown Server"} for g in gw_guilds]
            with _CACHE_LOCK:
                _GUILDS_CACHE[tok_h] = (now, list(guilds))
            return guilds, 200, ""

    if not force_refresh:
        with _CACHE_LOCK:
            cached = _GUILDS_CACHE.get(tok_h)
            if cached and (now - cached[0]) < CACHE_TTL_SECONDS:
                return list(cached[1]), 200, ""

    data, status, err = _api_get(f"{API_BASE}/users/@me/guilds", token)
    if status != 200 or not isinstance(data, list):
        return [], status, err
    guilds = [{"id": str(g.get("id", "")), "name": g.get("name") or "Unknown Server"} for g in data if g.get("id")]
    with _CACHE_LOCK:
        _GUILDS_CACHE[tok_h] = (time.time(), list(guilds))
    return guilds, 200, ""


def _fetch_guild_name(token, guild_id):
    tok_h = _tok_key(token)
    with _CACHE_LOCK:
        cached = _GUILDS_CACHE.get(tok_h)
        if cached:
            for g in cached[1]:
                if g.get("id") == str(guild_id):
                    return g.get("name") or str(guild_id)
    data, status, _ = _api_get(f"{API_BASE}/guilds/{guild_id}", token)
    if status == 200 and isinstance(data, dict):
        return data.get("name") or guild_id
    return guild_id


def _search_guild_members(token, guild_id, query, limit=25, cancel_event=None):
    """Searches guild members using ONLY Discord's user-token POST /members-search (never bot GET /members/search)."""
    payload = {
        "and_query": {
            "usernames": {"or_query": [query]},
        },
        "limit": limit,
    }
    post_data, post_status, post_err = _api_post(
        f"{API_BASE}/guilds/{guild_id}/members-search",
        token,
        payload,
        retries=1,
        cancel_event=cancel_event,
    )
    if post_status == 200:
        return _extract_members_from_payload(post_data), 200, ""
    return [], post_status, post_err


def _is_fatal_token_error(status, err):
    if status == 401:
        return True
    err_low = str(err or "").lower()
    if status == 403 and any(k in err_low for k in ("captcha", "verify", "40002", "40007", "suspended", "disabled")):
        return True
    return False


def _record_seen_members(token, raw_hits):
    tok_h = _tok_key(token)
    now = time.time()
    with _CACHE_LOCK:
        bucket = _SEEN_MEMBERS_CACHE.setdefault(tok_h, (now, {}))
        if (now - bucket[0]) >= CACHE_TTL_SECONDS:
            bucket = (now, {})
        members_map = bucket[1]
        for gid, gname, members in raw_hits:
            for m in members or []:
                user = m.get("user") or {}
                uid = str(user.get("id") or "")
                if not uid:
                    continue
                entry = members_map.get(uid)
                if not entry:
                    entry = {"user": dict(user), "servers": {}}
                    members_map[uid] = entry
                else:
                    entry["user"].update({k: v for k, v in user.items() if v is not None})
                entry["servers"][(str(gid), str(gname))] = m.get("nick") or ""
        _SEEN_MEMBERS_CACHE[tok_h] = (now, members_map)


def _search_cached_members(token, scope, query):
    tok_h = _tok_key(token)
    q_low = str(query or "").strip().lower()
    if not q_low:
        return []
    now = time.time()
    hits_by_guild = {}
    with _CACHE_LOCK:
        bucket = _SEEN_MEMBERS_CACHE.get(tok_h)
        if not bucket or (now - bucket[0]) >= CACHE_TTL_SECONDS:
            return []
        for entry in bucket[1].values():
            user = entry["user"]
            for (gid, gname), nick in entry["servers"].items():
                if scope != "all" and str(gid) != str(scope):
                    continue
                candidate = {"user": user, "nick": nick}
                if _member_matches_query(candidate, q_low):
                    hits_by_guild.setdefault((gid, gname), []).append(candidate)
    return [(gid, gname, ms) for (gid, gname), ms in hits_by_guild.items()]


def scan_guilds_gently(token, guilds, query, limit=25, cancel_event=None, on_guild_done=None, max_guilds=None, gateway_cb=None):
    """Paces gently across guilds using Gateway OP 8 (single-guild) and user REST /members-search."""
    tok_h = _tok_key(token)
    scan_list = list(guilds or [])[: (max_guilds or MAX_GUILDS_SCAN)]
    total = len(scan_list)
    raw_hits = []
    errors = 0
    scanned = 0
    aborted_reason = ""
    consecutive_429 = 0

    for idx, g in enumerate(scan_list):
        if cancel_event is not None and cancel_event.is_set():
            aborted_reason = "superseded"
            break

        gid = str(g.get("id") or "")
        gname = g.get("name") or gid
        if not gid:
            continue

        gw_matched = []
        if gateway_cb is not None:
            try:
                gw_hits = gateway_cb(token, [gid], query) or []
                for _, _, ms in gw_hits:
                    if ms:
                        gw_matched.extend(ms)
            except Exception:
                gw_matched = []

        if gw_matched:
            scanned += 1
            consecutive_429 = 0
            hit = (gid, gname, gw_matched)
            raw_hits.append(hit)
            _record_seen_members(token, [hit])
            if on_guild_done:
                on_guild_done(scanned, total, list(raw_hits), errors, "")
        else:
            now = time.time()
            with _CACHE_LOCK:
                blocked_ts = _REST_403_GUILDS.get((tok_h, gid), 0.0)
            skip_rest = (now - blocked_ts) < CACHE_TTL_SECONDS

            if skip_rest:
                scanned += 1
                if on_guild_done:
                    on_guild_done(scanned, total, list(raw_hits), errors, "")
            else:
                members, m_status, m_err = _search_guild_members(
                    token, gid, query, limit=limit, cancel_event=cancel_event
                )
                scanned += 1
                if m_status == 200:
                    consecutive_429 = 0
                    if members:
                        hit = (gid, gname, members)
                        raw_hits.append(hit)
                        _record_seen_members(token, [hit])
                elif _is_fatal_token_error(m_status, m_err):
                    aborted_reason = f"Discord rejected token (HTTP {m_status}). Stopped scanning to protect your account."
                    errors += 1
                    if on_guild_done:
                        on_guild_done(scanned, total, list(raw_hits), errors, aborted_reason)
                    break
                elif m_status == 403:
                    with _CACHE_LOCK:
                        _REST_403_GUILDS[(tok_h, gid)] = time.time()
                elif m_status == 202:
                    with _CACHE_LOCK:
                        _INCOMPLETE_SCANS.add(tok_h)
                elif m_status == 429:
                    errors += 1
                    consecutive_429 += 1
                    with _CACHE_LOCK:
                        _INCOMPLETE_SCANS.add(tok_h)
                    if consecutive_429 >= 2:
                        aborted_reason = "Rate limited by Discord (HTTP 429). Paused scanning to protect your account."
                        if on_guild_done:
                            on_guild_done(scanned, total, list(raw_hits), errors, aborted_reason)
                        break
                elif m_status not in (200, 202, 400, 404, 0):
                    errors += 1
                    with _CACHE_LOCK:
                        _INCOMPLETE_SCANS.add(tok_h)

                if on_guild_done:
                    on_guild_done(scanned, total, list(raw_hits), errors, "")

        if idx < total - 1:
            lo, hi = GUILD_PACE_RANGE
            if hi > 0:
                delay = random.uniform(lo, hi)
                if cancel_event is not None:
                    if cancel_event.wait(delay):
                        aborted_reason = "superseded"
                        break
                else:
                    time.sleep(delay)

    return raw_hits, scanned, errors, aborted_reason


def _member_matches_query(member, query_lower):
    user = member.get("user") or {}
    fields = (
        str(user.get("id") or ""),
        str(user.get("username") or "").lower(),
        str(user.get("global_name") or "").lower(),
        str(member.get("nick") or "").lower(),
    )
    return any(query_lower in f for f in fields if f)


def _search_relationships_and_dms(token, query, cancel_event=None, force_refresh=False):
    """Searches friends/relationships and DM recipients using Gateway session or cached contacts."""
    from utils import extract_contacts_from_session, get_registered_discord_bot
    tok_h = _tok_key(token)
    q_low = query.lower()
    now = time.time()

    rels = None
    dms = None
    bot = get_registered_discord_bot(token)
    if bot is not None:
        gw_rels, gw_dms = extract_contacts_from_session(getattr(getattr(bot, "gateway", None), "session", None))
        if gw_rels or gw_dms:
            rels, dms = gw_rels, gw_dms
            with _CACHE_LOCK:
                _CONTACTS_CACHE[tok_h] = (now, rels, dms)

    if (rels is None or dms is None) and not force_refresh:
        with _CACHE_LOCK:
            cached = _CONTACTS_CACHE.get(tok_h)
            if cached and (now - cached[0]) < CACHE_TTL_SECONDS:
                _, rels, dms = cached

    if rels is None or dms is None:
        rel_data, rel_status, _ = _api_get(f"{API_BASE}/users/@me/relationships", token, retries=1, cancel_event=cancel_event)
        rels = rel_data if (rel_status == 200 and isinstance(rel_data, list)) else []
        if cancel_event is not None and cancel_event.is_set():
            return []
        dm_data, dm_status, _ = _api_get(f"{API_BASE}/users/@me/channels", token, retries=1, cancel_event=cancel_event)
        dms = dm_data if (dm_status == 200 and isinstance(dm_data, list)) else []
        if rel_status == 200 or dm_status == 200:
            with _CACHE_LOCK:
                _CONTACTS_CACHE[tok_h] = (time.time(), rels, dms)

    hits = []
    matched_rels = []
    for rel in rels:
        if not isinstance(rel, dict):
            continue
        user = rel.get("user")
        if not isinstance(user, dict):
            continue
        member_like = {"user": user, "nick": rel.get("nickname") or ""}
        if _member_matches_query(member_like, q_low):
            matched_rels.append(member_like)
    if matched_rels:
        hits.append(("friends", "Friends & Relationships", matched_rels))

    matched_dms = []
    seen_dm_uids = set()
    for ch in dms:
        if not isinstance(ch, dict):
            continue
        for user in ch.get("recipients") or []:
            if not isinstance(user, dict):
                continue
            uid = str(user.get("id") or "")
            if not uid or uid in seen_dm_uids:
                continue
            member_like = {"user": user, "nick": ch.get("name") or ""}
            if _member_matches_query(member_like, q_low):
                seen_dm_uids.add(uid)
                matched_dms.append(member_like)
    if matched_dms:
        hits.append(("dms", "Direct Messages", matched_dms))

    if hits:
        _record_seen_members(token, hits)
    return hits


def start_background_search(token, scope, query, gateway_cb=None, force_refresh=False):
    """
    Queues a single deduplicated gentle background search per token.
    Supersedes any in-flight scan for the same token and returns initial cached/gateway hits right away.
    """
    tok_h = _tok_key(token)
    scope_clean = str(scope or "all").strip().lower()
    query_clean = str(query or "").strip()
    q_low = query_clean.lower()

    # Fast cache hit for exact repeated query
    if not force_refresh:
        with _CACHE_LOCK:
            qc = _QUERY_CACHE.get((tok_h, scope_clean, q_low))
            if qc and (time.time() - qc[0]) < QUERY_CACHE_TTL_SECONDS:
                cached_results = list(qc[1])
                job_id = uuid.uuid4().hex[:12]
                snapshot = {
                    "ok": True,
                    "job_id": job_id,
                    "pending": False,
                    "cached": True,
                    "query": query_clean,
                    "scope": f"{scope_clean.upper()} (cached)" if scope_clean == "all" else scope_clean,
                    "scanned": 0,
                    "total_guilds": 0,
                    "errors": 0,
                    "total": len(cached_results),
                    "results": cached_results,
                    "error": "",
                }
                with _JOBS_LOCK:
                    _JOBS[job_id] = snapshot
                return dict(snapshot)

    cancel_ev = threading.Event()
    job_id = uuid.uuid4().hex[:12]

    # Seed immediate local results from member cache + passive gateway cache
    seed_hits = list(_search_cached_members(token, scope_clean, query_clean))
    if gateway_cb:
        try:
            with _CACHE_LOCK:
                cached_g = _GUILDS_CACHE.get(tok_h)
                seed_gids = [g["id"] for g in cached_g[1][:MAX_GUILDS_SCAN]] if cached_g else ([] if scope_clean == "all" else [scope_clean])
            if scope_clean != "all" and scope_clean.isdigit():
                seed_gids = [scope_clean]
            seed_hits.extend(gateway_cb(token, seed_gids, query_clean) or [])
        except Exception:
            pass
    initial_results = _merge_matches(seed_hits, query_clean)

    job = {
        "ok": True,
        "job_id": job_id,
        "pending": True,
        "cached": False,
        "query": query_clean,
        "scope": "ALL servers + contacts" if scope_clean == "all" else f"Server {scope_clean}",
        "scanned": 0,
        "total_guilds": 0,
        "errors": 0,
        "total": len(initial_results),
        "results": initial_results,
        "error": "",
    }

    with _JOBS_LOCK:
        prev_ev = _ACTIVE_CANCEL_BY_TOK.get(tok_h)
        if prev_ev is not None:
            prev_ev.set()
        _ACTIVE_CANCEL_BY_TOK[tok_h] = cancel_ev
        _JOBS[job_id] = job
        # Cap stored job history cleanly
        if len(_JOBS) > 40:
            for old_id in list(_JOBS.keys())[:-25]:
                if old_id != job_id:
                    _JOBS.pop(old_id, None)

    scan_lock = _get_scan_lock(tok_h)

    def _bg_worker():
        with scan_lock:
            if cancel_ev.is_set():
                with _JOBS_LOCK:
                    job["pending"] = False
                return

            try:
                all_hits = list(seed_hits)
                if scope_clean == "all":
                    guilds, g_status, g_err = _fetch_guilds(token, force_refresh=force_refresh)
                    if g_status != 200:
                        reason = (
                            "Invalid or expired Discord token (HTTP 401)."
                            if g_status == 401
                            else f"Could not fetch servers (HTTP {g_status}): {g_err}"
                        )
                        with _JOBS_LOCK:
                            job["pending"] = False
                            job["error"] = reason
                        return
                    if cancel_ev.is_set():
                        with _JOBS_LOCK:
                            job["pending"] = False
                        return

                    all_hits.extend(_search_relationships_and_dms(token, query_clean, cancel_event=cancel_ev, force_refresh=force_refresh))

                    merged = _merge_matches(all_hits, query_clean)
                    with _JOBS_LOCK:
                        job["total_guilds"] = min(len(guilds), MAX_GUILDS_SCAN)
                        job["scope"] = f"ALL ({job['total_guilds']} servers + contacts)"
                        job["results"] = merged
                        job["total"] = len(merged)

                    if cancel_ev.is_set():
                        with _JOBS_LOCK:
                            job["pending"] = False
                        return

                    def _on_progress(scanned_n, total_n, guild_hits, err_n, abort_msg):
                        combined = _merge_matches(all_hits + guild_hits, query_clean)
                        with _JOBS_LOCK:
                            job["scanned"] = scanned_n
                            job["total_guilds"] = total_n
                            job["errors"] = err_n
                            job["results"] = combined
                            job["total"] = len(combined)
                            if abort_msg and abort_msg != "superseded":
                                job["error"] = abort_msg

                    with _CACHE_LOCK:
                        _INCOMPLETE_SCANS.discard(tok_h)
                    guild_hits, scanned_n, err_n, abort_msg = scan_guilds_gently(
                        token,
                        guilds,
                        query_clean,
                        limit=25,
                        cancel_event=cancel_ev,
                        on_guild_done=_on_progress,
                        gateway_cb=gateway_cb,
                    )
                    with _CACHE_LOCK:
                        had_incomplete = tok_h in _INCOMPLETE_SCANS or err_n > 0
                        _INCOMPLETE_SCANS.discard(tok_h)
                    final_results = _merge_matches(all_hits + guild_hits, query_clean)
                    if not cancel_ev.is_set() and not abort_msg and (final_results or (gateway_cb is not None and not had_incomplete)):
                        with _CACHE_LOCK:
                            _QUERY_CACHE[(tok_h, scope_clean, q_low)] = (time.time(), list(final_results))
                    with _JOBS_LOCK:
                        job["scanned"] = scanned_n
                        job["errors"] = err_n
                        job["results"] = final_results
                        job["total"] = len(final_results)
                        if abort_msg and abort_msg != "superseded":
                            job["error"] = abort_msg
                        job["pending"] = False
                    return

                # Single guild background search
                if not scope_clean.isdigit():
                    with _JOBS_LOCK:
                        job["pending"] = False
                        job["error"] = f"Invalid server ID '{scope_clean}'."
                    return

                g_name = _fetch_guild_name(token, scope_clean)
                with _JOBS_LOCK:
                    job["total_guilds"] = 1
                    job["scope"] = f"{g_name} ({scope_clean})"

                members = []
                m_status, m_err = 0, ""
                if gateway_cb:
                    try:
                        gw_hits = gateway_cb(token, [scope_clean], query_clean) or []
                        for _, _, ms in gw_hits:
                            if ms:
                                members.extend(ms)
                        if members:
                            hit = (scope_clean, g_name, members)
                            all_hits.append(hit)
                            _record_seen_members(token, [hit])
                    except Exception:
                        pass

                if not members:
                    with _CACHE_LOCK:
                        blocked_ts = _REST_403_GUILDS.get((tok_h, scope_clean), 0.0)
                    if (time.time() - blocked_ts) < CACHE_TTL_SECONDS:
                        m_status, m_err = 403, "Missing Access (cached)"
                    else:
                        rest_members, m_status, m_err = _search_guild_members(
                            token, scope_clean, query_clean, limit=100, cancel_event=cancel_ev
                        )
                        if m_status == 200 and rest_members:
                            hit = (scope_clean, g_name, rest_members)
                            all_hits.append(hit)
                            _record_seen_members(token, [hit])
                        elif m_status == 403:
                            with _CACHE_LOCK:
                                _REST_403_GUILDS[(tok_h, scope_clean)] = time.time()

                final_results = _merge_matches(all_hits, query_clean)
                err_msg = ""
                if m_status not in (200, 0) and not final_results:
                    err_msg = {
                        202: "Discord is indexing members for this server (HTTP 202). Retry in ~15 seconds.",
                        401: "Invalid or expired Discord token (HTTP 401).",
                        403: "No permission / server search blocked for this server.",
                        404: "Server not found.",
                        429: "Rate limited by Discord. Try again shortly.",
                    }.get(m_status, f"HTTP {m_status}: {m_err}")
                elif not cancel_ev.is_set() and (final_results or m_status == 200):
                    with _CACHE_LOCK:
                        _QUERY_CACHE[(tok_h, scope_clean, q_low)] = (time.time(), list(final_results))

                with _JOBS_LOCK:
                    job["scanned"] = 1
                    job["results"] = final_results
                    job["total"] = len(final_results)
                    job["error"] = err_msg
                    job["pending"] = False
            except Exception as e:
                with _JOBS_LOCK:
                    job["pending"] = False
                    job["error"] = str(e)

    threading.Thread(target=_bg_worker, daemon=True).start()
    with _JOBS_LOCK:
        return dict(job)


def get_search_job(job_id):
    with _JOBS_LOCK:
        job = _JOBS.get(str(job_id or "").strip())
        if not job:
            return None
        return dict(job)


def _score_match(member, query_lower):
    user = member.get("user") or {}
    uid = str(user.get("id") or "")
    username = (user.get("username") or "").lower()
    global_name = (user.get("global_name") or "").lower()
    nick = (member.get("nick") or "").lower()

    if query_lower in (uid, username, global_name, nick):
        return 0
    if any(field.startswith(query_lower) for field in (username, global_name, nick) if field):
        return 1
    if any(query_lower in field for field in (username, global_name, nick, uid) if field):
        return 2
    return 3


def _merge_matches(raw_results_by_guild, query):
    """
    Aggregates member hits by user_id across one or more servers.
    raw_results_by_guild: list of (guild_id, guild_name, members_list)
    """
    q_low = query.lower()
    users = {}

    for guild_id, guild_name, members in raw_results_by_guild:
        for member in members:
            user = member.get("user") or {}
            uid = str(user.get("id") or "")
            if not uid:
                continue
            username = user.get("username") or "unknown"
            discrim = user.get("discriminator")
            handle = f"{username}#{discrim}" if discrim and discrim != "0" else f"@{username}"
            global_name = user.get("global_name") or ""
            avatar = user.get("avatar") or ""
            nick = member.get("nick") or ""
            score = _score_match(member, q_low)

            entry = users.get(uid)
            if not entry:
                entry = {
                    "id": uid,
                    "username": username,
                    "handle": handle,
                    "global_name": global_name,
                    "avatar": avatar,
                    "avatar_url": _build_avatar_url(uid, avatar),
                    "bot": bool(user.get("bot")),
                    "score": score,
                    "servers": [],
                    "_seen_guilds": set(),
                }
                users[uid] = entry
            else:
                if score < entry["score"]:
                    entry["score"] = score
                if global_name and not entry["global_name"]:
                    entry["global_name"] = global_name
                if avatar and not entry["avatar"]:
                    entry["avatar"] = avatar
                    entry["avatar_url"] = _build_avatar_url(uid, avatar)

            if guild_id not in entry["_seen_guilds"]:
                entry["_seen_guilds"].add(guild_id)
                entry["servers"].append({
                    "id": guild_id,
                    "name": guild_name,
                    "nick": nick,
                })

    ranked = sorted(
        users.values(),
        key=lambda u: (u["score"], -len(u["servers"]), u["username"].lower()),
    )
    for u in ranked:
        u.pop("_seen_guilds", None)
    return ranked


def _format_results_page(session, prefix):
    results = session["results"]
    total = len(results)
    total_pages = max(1, math.ceil(total / PER_PAGE))
    page = max(1, min(session.get("page", 1), total_pages))
    session["page"] = page

    start_idx = (page - 1) * PER_PAGE
    end_idx = min(start_idx + PER_PAGE, total)
    page_items = results[start_idx:end_idx]

    scope_label = session["scope_label"]
    query = session["query"]

    lines = [
        f"Query: \"{_trim(query, 26)}\" | Scope: {_trim(scope_label, 24)}",
        f"Matches: {total} | Page {page}/{total_pages}",
        "------------------------------------------",
    ]
    text_lines = [
        f"[USER SEARCH: \"{_trim(query, 40)}\"]",
        f"Scope: {scope_label} | Matches: {total} | Page {page}/{total_pages}\n",
    ]

    for idx, u in enumerate(page_items, start=start_idx + 1):
        display = u["global_name"] or u["username"]
        bot_tag = " [BOT]" if u["bot"] else ""
        lines.append(f"{idx:>2}. {_trim(display, 24)}{bot_tag} ({u['handle']})")
        lines.append(f"    ID: {u['id']} | Servers: {len(u['servers'])}")
        for srv in u["servers"][:2]:
            nick_str = f" (nick: {_trim(srv['nick'], 16)})" if srv["nick"] else ""
            lines.append(f"    - {_trim(srv['name'], 24)} [{srv['id']}]{nick_str}")
        if len(u["servers"]) > 2:
            lines.append(f"    - +{len(u['servers']) - 2} more server(s)")

        srv_text = ", ".join(
            f"`{s['name']}` (`{s['id']}`)" + (f" nick:`{s['nick']}`" if s["nick"] else "")
            for s in u["servers"][:5]
        )
        if len(u["servers"]) > 5:
            srv_text += f" +{len(u['servers']) - 5} more"
        text_lines.append(
            f"**{idx}.** **{display}**{bot_tag} (`{u['handle']}`) — ID: `{u['id']}`\n"
            f"> Servers: {srv_text}"
        )

    lines.append("------------------------------------------")
    lines.append(f"Pages: {prefix}suser n (next) | {prefix}suser p (prev)")
    text_lines.append(f"\nPages: `{prefix}suser n` (next) | `{prefix}suser p` (prev)")

    return lines, f"USER SEARCH ({page}/{total_pages})", "\n".join(text_lines)


def handle_suser(ctx):
    """
    .suser <server_id> <name>
    .suser this <name>
    .suser all <name>
    .suser n | p
    """
    prefix = ctx.prefix
    args = ctx.args
    sess_key = (ctx.channel_id, ctx.author_id)

    if len(args) < 2:
        lines = [
            "DISCORD USER FINDER",
            "------------------------------------------",
            f"All Servers:   {prefix}suser <name>",
            f"All Explicit:  {prefix}suser all <name>",
            f"This Server:   {prefix}suser this <name>",
            f"Single Server: {prefix}suser <server_id> <name>",
            f"Pages:         {prefix}suser n | {prefix}suser p",
            "------------------------------------------",
            "Matches username, global display name & nickname.",
        ]
        return lines, "USER FINDER GUIDE", ""

    sub = args[1].lower()

    # Pagination
    if sub in ("n", "next", "p", "prev", "previous") and len(args) == 2:
        session = SUSER_SESSIONS.get(sess_key)
        if not session or not session.get("results"):
            return (
                [f"No active user search. Run {prefix}suser <name> first."],
                "NO SEARCH SESSION",
                "",
            )
        total_pages = max(1, math.ceil(len(session["results"]) / PER_PAGE))
        if sub in ("n", "next"):
            if session["page"] >= total_pages:
                return [f"Already on last page ({session['page']}/{total_pages})."], "LAST PAGE", ""
            session["page"] += 1
        else:
            if session["page"] <= 1:
                return [f"Already on first page (1/{total_pages})."], "FIRST PAGE", ""
            session["page"] -= 1
        return _format_results_page(session, prefix)

    if sub in ("all", "this", "here", "current") or sub.isdigit():
        if len(args) < 3:
            lines = [
                "MISSING SEARCH NAME",
                "------------------------------------------",
                f"Syntax: {prefix}suser [server_id | this | all] <name>",
                f"Example: {prefix}suser rayzien",
                f"Example: {prefix}suser 123456789012345678 alice",
            ]
            return lines, "USER FINDER USAGE", ""
        scope = sub
        query = " ".join(args[2:]).strip()
    else:
        scope = "all"
        query = " ".join(args[1:]).strip()

    if not query:
        return [f"Usage: {prefix}suser [server_id | this | all] <name>"], "USER FINDER USAGE", ""

    # Case 1: Search ALL servers gently in background with serialized lock per token
    if scope == "all":
        def _worker():
            tok_h = _tok_key(ctx.token)
            with _get_scan_lock(tok_h):
                guilds, status, err = _fetch_guilds(ctx.token)
                if status != 200 or not guilds:
                    _send_temp_card(
                        ctx.token, ctx.channel_id, ctx.bot,
                        "USER SEARCH FAILED",
                        [f"Could not list servers (HTTP {status}).", _trim(err, 50)],
                        "",
                    )
                    return

                try:
                    import web_server as _ws
                    gw_cb = getattr(_ws, "_GATEWAY_SEARCH_CALLBACK", None)
                except Exception:
                    gw_cb = None
                guild_hits, scanned_n, errors, abort_reason = scan_guilds_gently(ctx.token, guilds, query, limit=25, gateway_cb=gw_cb)
                raw_hits = list(guild_hits) + _search_relationships_and_dms(ctx.token, query)
                results = _merge_matches(raw_hits, query)
                if not results:
                    msg = f"No users matching '{query}' across {scanned_n} server(s)."
                    extra = f" ({abort_reason})" if abort_reason else (f" ({errors} error(s))" if errors else "")
                    _send_temp_card(
                        ctx.token, ctx.channel_id, ctx.bot,
                        "NO USERS FOUND",
                        [msg, f"Scanned: {scanned_n} server(s){extra}"],
                        "",
                    )
                    return

                session = {
                    "query": query,
                    "scope_label": f"ALL ({scanned_n} servers)",
                    "results": results,
                    "page": 1,
                }
                SUSER_SESSIONS[sess_key] = session
                lines, title, text_msg = _format_results_page(session, prefix)
                _send_temp_card(ctx.token, ctx.channel_id, ctx.bot, title, lines, text_msg)

        threading.Thread(target=_worker, daemon=True).start()
        ack_lines = [
            f"Scanning all servers gently for \"{_trim(query, 28)}\"...",
            "------------------------------------------",
            "Results will post here shortly.",
        ]
        return ack_lines, "SEARCHING ALL SERVERS", ""

    # Case 2: Current server shorthand
    if scope in ("this", "here", "current"):
        if not ctx.guild_id:
            return (
                ["Current channel is a DM, not a server.", f"Pass a server ID or use: {prefix}suser all {query}"],
                "NOT IN A SERVER",
                "",
            )
        guild_id = str(ctx.guild_id)
    elif scope.isdigit():
        guild_id = scope
    else:
        return (
            [f"Invalid server ID: '{scope}'", f"Use a numeric server ID, 'this', or 'all'."],
            "INVALID SERVER ID",
            "",
        )

    try:
        import web_server as _ws
        gw_cb = getattr(_ws, "_GATEWAY_SEARCH_CALLBACK", None)
    except Exception:
        gw_cb = None

    raw_hits = []
    guild_name = _fetch_guild_name(ctx.token, guild_id)
    if gw_cb is not None:
        try:
            raw_hits.extend(gw_cb(ctx.token, [guild_id], query) or [])
        except Exception:
            pass

    if raw_hits:
        results = _merge_matches(raw_hits, query)
    else:
        members, status, err = _search_guild_members(ctx.token, guild_id, query, limit=100)
        if status != 200:
            reason = {
                403: "No permission / not a member of that server.",
                404: "Server not found.",
                429: "Rate limited by Discord. Try again shortly.",
            }.get(status, f"HTTP {status}: {_trim(err, 42)}")
            return (
                [f"Server ID: {guild_id}", f"Error: {reason}"],
                "USER SEARCH FAILED",
                "",
            )
        results = _merge_matches([(guild_id, guild_name, members)], query)
    if not results:
        return (
            [f"Server: {_trim(guild_name, 34)} ({guild_id})", f"No users matching \"{_trim(query, 28)}\"."],
            "NO USERS FOUND",
            "",
        )

    session = {
        "query": query,
        "scope_label": f"{guild_name} ({guild_id})",
        "results": results,
        "page": 1,
    }
    SUSER_SESSIONS[sess_key] = session
    return _format_results_page(session, prefix)


def setup(registry):
    registry.register_command(
        "suser",
        handle_suser,
        aliases=["finduser", "searchuser"],
        desc="Search users by username/display name in one server ID or all servers.",
        usage=".suser <server_id | this | all> <name> | .suser <n | p>",
    )
