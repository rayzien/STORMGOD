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
import math
import re
import threading
import time

import requests

from commands.media_engine import _send_temp_card

COG = {
    "name": "suser",
    "version": "1.0.0",
    "author": "stormgod",
    "description": "Search users by username/display name in one server or all servers (.suser)",
    "enabled": True,
}

# Per-(channel_id, author_id) last search session cache
SUSER_SESSIONS = {}

PER_PAGE = 8
MAX_GUILDS_SCAN = 100
REQUEST_TIMEOUT = 10
API_BASE = "https://discord.com/api/v9"


def _trim(text, limit):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)] + "..."


def _headers(token):
    return {
        "Authorization": token,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    }


def _api_get(url, token, params=None, retries=2):
    headers = _headers(token)
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        except Exception as e:
            return None, 0, str(e)

        if r.status_code == 429 and attempt < retries:
            try:
                wait = float(r.json().get("retry_after", 1.5))
            except Exception:
                wait = 1.5
            time.sleep(min(max(wait, 0.5), 5.0))
            continue

        if r.status_code == 200:
            try:
                return r.json(), 200, ""
            except Exception as e:
                return None, 200, f"Invalid JSON: {e}"

        return None, r.status_code, r.text[:160]
    return None, 429, "Rate limited"


def _fetch_guilds(token):
    data, status, err = _api_get(f"{API_BASE}/users/@me/guilds", token)
    if status != 200 or not isinstance(data, list):
        return [], status, err
    return [{"id": str(g.get("id", "")), "name": g.get("name") or "Unknown Server"} for g in data if g.get("id")], 200, ""


def _fetch_guild_name(token, guild_id):
    data, status, _ = _api_get(f"{API_BASE}/guilds/{guild_id}", token)
    if status == 200 and isinstance(data, dict):
        return data.get("name") or guild_id
    return guild_id


def _search_guild_members(token, guild_id, query, limit=25):
    data, status, err = _api_get(
        f"{API_BASE}/guilds/{guild_id}/members/search",
        token,
        params={"query": query, "limit": limit},
    )
    if status != 200 or not isinstance(data, list):
        return [], status, err
    return data, 200, ""


def _score_match(member, query_lower):
    user = member.get("user") or {}
    username = (user.get("username") or "").lower()
    global_name = (user.get("global_name") or "").lower()
    nick = (member.get("nick") or "").lower()

    if query_lower in (username, global_name, nick):
        return 0
    if any(field.startswith(query_lower) for field in (username, global_name, nick) if field):
        return 1
    if any(query_lower in field for field in (username, global_name, nick) if field):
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
            nick = member.get("nick") or ""
            score = _score_match(member, q_low)

            entry = users.get(uid)
            if not entry:
                entry = {
                    "id": uid,
                    "username": username,
                    "handle": handle,
                    "global_name": global_name,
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
        "──────────────────────────────────────────",
    ]
    text_lines = [
        f"🔎 **[ USER SEARCH — \"{_trim(query, 40)}\" ]**",
        f"Scope: `{scope_label}` | Matches: **{total}** | Page **{page}/{total_pages}**\n",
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

    lines.append("──────────────────────────────────────────")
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
            "──────────────────────────────────────────",
            f"Single Server: {prefix}suser <server_id> <name>",
            f"This Server:   {prefix}suser this <name>",
            f"All Servers:   {prefix}suser all <name>",
            f"Pages:         {prefix}suser n  |  {prefix}suser p",
            "──────────────────────────────────────────",
            "Matches username, global display name & nickname.",
        ]
        text_msg = (
            f"🔎 **[ USER FINDER ]**\n"
            f"• `{prefix}suser <server_id> <name>` — Search inside a specific server\n"
            f"• `{prefix}suser this <name>` — Search inside the current server\n"
            f"• `{prefix}suser all <name>` — Search across all servers you're in\n"
            f"• `{prefix}suser n` / `{prefix}suser p` — Turn result pages"
        )
        return lines, "USER FINDER GUIDE", text_msg

    sub = args[1].lower()

    # Pagination
    if sub in ("n", "next", "p", "prev", "previous") and len(args) == 2:
        session = SUSER_SESSIONS.get(sess_key)
        if not session or not session.get("results"):
            return (
                [f"No active user search. Run {prefix}suser <server_id|all> <name> first."],
                "NO SEARCH SESSION",
                f"❌ No active user search. Run `{prefix}suser <server_id|all> <name>` first.",
            )
        total_pages = max(1, math.ceil(len(session["results"]) / PER_PAGE))
        if sub in ("n", "next"):
            if session["page"] >= total_pages:
                return [f"Already on last page ({session['page']}/{total_pages})."], "LAST PAGE", f"ℹ️ Already on last page (**{session['page']}/{total_pages}**)."
            session["page"] += 1
        else:
            if session["page"] <= 1:
                return [f"Already on first page (1/{total_pages})."], "FIRST PAGE", "ℹ️ Already on first page (**1**)."
            session["page"] -= 1
        return _format_results_page(session, prefix)

    if len(args) < 3:
        lines = [
            "MISSING SEARCH NAME",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}suser <server_id | this | all> <name>",
            f"Example: {prefix}suser all rayzien",
            f"Example: {prefix}suser 123456789012345678 alice",
        ]
        return lines, "USER FINDER USAGE", f"Usage: `{prefix}suser <server_id | this | all> <name>`"

    scope = sub
    query = " ".join(args[2:]).strip()
    if not query:
        return [f"Usage: {prefix}suser <server_id | this | all> <name>"], "USER FINDER USAGE", f"Usage: `{prefix}suser <server_id | this | all> <name>`"

    # Case 1: Search ALL servers (background thread so gateway stays responsive)
    if scope == "all":
        def _worker():
            guilds, status, err = _fetch_guilds(ctx.token)
            if status != 200 or not guilds:
                _send_temp_card(
                    ctx.token, ctx.channel_id, ctx.bot,
                    "USER SEARCH FAILED",
                    [f"Could not list servers (HTTP {status}).", _trim(err, 50)],
                    f"❌ Could not fetch your server list (HTTP {status}): `{err}`",
                )
                return

            scan_list = guilds[:MAX_GUILDS_SCAN]
            raw_hits = []
            errors = 0
            for g in scan_list:
                members, m_status, _ = _search_guild_members(ctx.token, g["id"], query, limit=25)
                if m_status == 200 and members:
                    raw_hits.append((g["id"], g["name"], members))
                elif m_status not in (200, 403, 404):
                    errors += 1
                time.sleep(0.08)

            results = _merge_matches(raw_hits, query)
            if not results:
                msg = f"No users matching '{query}' across {len(scan_list)} server(s)."
                extra = f" ({errors} request error(s))" if errors else ""
                _send_temp_card(
                    ctx.token, ctx.channel_id, ctx.bot,
                    "NO USERS FOUND",
                    [msg, f"Scanned: {len(scan_list)} server(s){extra}"],
                    f"❌ {msg}{extra}",
                )
                return

            session = {
                "query": query,
                "scope_label": f"ALL ({len(scan_list)} servers)",
                "results": results,
                "page": 1,
            }
            SUSER_SESSIONS[sess_key] = session
            lines, title, text_msg = _format_results_page(session, prefix)
            _send_temp_card(ctx.token, ctx.channel_id, ctx.bot, title, lines, text_msg)

        threading.Thread(target=_worker, daemon=True).start()
        ack_lines = [
            f"Scanning all servers for \"{_trim(query, 28)}\"...",
            "──────────────────────────────────────────",
            "Results will post here shortly.",
        ]
        return ack_lines, "SEARCHING ALL SERVERS", f"🔎 Scanning all servers for **`{query}`**..."

    # Case 2: Current server shorthand
    if scope in ("this", "here", "current"):
        if not ctx.guild_id:
            return (
                ["Current channel is a DM, not a server.", f"Pass a server ID or use: {prefix}suser all {query}"],
                "NOT IN A SERVER",
                f"⚠️ This is a DM. Use `{prefix}suser <server_id> {query}` or `{prefix}suser all {query}`.",
            )
        guild_id = str(ctx.guild_id)
    elif scope.isdigit():
        guild_id = scope
    else:
        return (
            [f"Invalid server ID: '{scope}'", f"Use a numeric server ID, 'this', or 'all'."],
            "INVALID SERVER ID",
            f"⚠️ Invalid server ID `{scope}`. Use a numeric server ID, `this`, or `all`.",
        )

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
            f"❌ Could not search server `{guild_id}`: {reason}",
        )

    guild_name = _fetch_guild_name(ctx.token, guild_id)
    results = _merge_matches([(guild_id, guild_name, members)], query)
    if not results:
        return (
            [f"Server: {_trim(guild_name, 34)} ({guild_id})", f"No users matching \"{_trim(query, 28)}\"."],
            "NO USERS FOUND",
            f"❌ No users matching `{query}` found in `{guild_name}` (`{guild_id}`).",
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
