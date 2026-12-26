"""
cogs/c-osint-discord.py — OSINT Discord Footprint & Metadata cog.
Commands: .snowflake, .userhist, .heatmap, .badges, .inviteresolve
Hooks: on_user_update, on_guild_member_update
"""

from datetime import datetime, timezone
import re
import threading
import time

import requests

from cogs._shared import (
    DEFAULT_UA,
    DISCORD_EPOCH_MS,
    ascii_clean,
    clamp_text,
    discord_cdn_avatar,
    get_conn,
    list_profile_changes,
    utc_now_str,
)
from utils import discord_http_request, read_config

COG = {
    "name": "c-osint-discord",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "osint",
    "description": "Discord OSINT: snowflake decoder, username/avatar history tracker, activity heatmap, badge parser, and invite/guild resolver.",
    "enabled": True,
}

_HIST_LOCK = threading.RLock()

_PUBLIC_FLAGS = [
    ("DISCORD_EMPLOYEE", 1 << 0),
    ("PARTNER", 1 << 1),
    ("HYPESQUAD_EVENTS", 1 << 2),
    ("BUG_HUNTER_L1", 1 << 3),
    ("HYPESQUAD_BRAVERY", 1 << 6),
    ("HYPESQUAD_BRILLIANCE", 1 << 7),
    ("HYPESQUAD_BALANCE", 1 << 8),
    ("EARLY_SUPPORTER", 1 << 9),
    ("TEAM_USER", 1 << 10),
    ("BUG_HUNTER_L2", 1 << 14),
    ("VERIFIED_BOT", 1 << 16),
    ("VERIFIED_BOT_DEV", 1 << 17),
    ("CERTIFIED_MOD", 1 << 18),
    ("HTTP_INTERACTIONS_BOT", 1 << 19),
    ("ACTIVE_DEVELOPER", 1 << 22),
]

_NITRO_TYPES = {0: "None", 1: "Nitro Classic", 2: "Nitro", 3: "Nitro Basic"}


def _discord_req(method: str, token: str, path: str, params=None, bot=None):
    if not token or token == "YOUR_TOKEN_HERE":
        return 401, {"message": "No Discord token configured"}
    try:
        url = f"https://discord.com/api/v10{path}"
        r = discord_http_request(
            method.upper(),
            url,
            token,
            content_type=None,
            bot=bot,
            params=params,
            respect_cooldown=True,
            max_wait=4.0,
            timeout=10,
        )
        data = r.json() if "json" in (r.headers.get("Content-Type") or "").lower() else {}
        return r.status_code, data
    except Exception as e:
        return 0, {"message": str(e)}


def _record_user_field(uid: str, field: str, new_val: str):
    if not uid or not new_val:
        return
    with _HIST_LOCK, get_conn() as conn:
        last = conn.execute(
            "SELECT new_val FROM user_history WHERE user_id = ? AND field = ? ORDER BY id DESC LIMIT 1",
            (uid, field),
        ).fetchone()
        old_val = str(last["new_val"]) if last else ""
        if old_val == new_val:
            return
        conn.execute(
            "INSERT INTO user_history (user_id, field, old_val, new_val, detected_at) VALUES (?, ?, ?, ?, ?)",
            (uid, field, old_val, new_val, utc_now_str()),
        )


def handle_snowflake(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}snowflake <discord_id>"
        return [usage], "SNOWFLAKE DECODER", usage
    m = re.search(r"(\d{15,22})", ctx.args[1])
    if not m:
        return ["Invalid snowflake ID."], "SNOWFLAKE DECODER", "Provide a 15-22 digit Discord snowflake ID."
    sid = int(m.group(1))
    ts_ms = (sid >> 22) + DISCORD_EPOCH_MS
    worker_id = (sid & 0x3E0000) >> 17
    proc_id = (sid & 0x1F000) >> 12
    incr = sid & 0xFFF
    dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
    age_days = max(0, int((datetime.now(timezone.utc) - dt).total_seconds() // 86400))

    lines = [
        f"Snowflake : {sid}",
        f"Created   : {dt.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} UTC (~{age_days} days ago)",
        f"Epoch ms  : {ts_ms}",
        f"Worker ID : {worker_id} | Process ID: {proc_id} | Increment: {incr}",
    ]
    return lines, "SNOWFLAKE DECODER", "\n".join(lines)


def handle_userhist(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}userhist <user_id>"
        return [usage], "USERNAME & AVATAR HISTORY", usage
    m = re.search(r"(\d{15,22})", ctx.args[1])
    if not m:
        return ["Provide numeric Discord user ID."], "USER HISTORY", "Invalid user ID."
    uid = m.group(1)

    with _HIST_LOCK, get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM user_history WHERE user_id = ? ORDER BY id DESC LIMIT 30", (uid,)).fetchall()]
    prof_rows = list_profile_changes(uid, limit=20)
    combined = sorted(rows + prof_rows, key=lambda r: (str(r.get("detected_at") or ""), int(r.get("id") or 0)))

    if not combined:
        return [f"No username/avatar history logged for {uid} yet.", "Updates are captured live via Gateway events."], "USER HISTORY", f"No history recorded yet for `{uid}`."

    lines = [f"History for {uid} ({len(combined)} event(s)):"]
    for it in combined[-18:]:
        old_s = clamp_text(it.get("old_val") or "[init]", 24)
        new_s = clamp_text(it.get("new_val") or "", 24)
        lines.append(f"[{it.get('detected_at')}] {it.get('field')}: {old_s} -> {new_s}")
    return lines, f"HISTORY: {uid}", "\n".join(lines[:14])


def handle_heatmap(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}heatmap <user_id> [channel_id]"
        return [usage], "ACTIVITY HEATMAP", usage
    m = re.search(r"(\d{15,22})", ctx.args[1])
    if not m:
        return ["Invalid target user ID."], "ACTIVITY HEATMAP", "Invalid target user ID."
    uid = m.group(1)
    cid = ctx.args[2] if len(ctx.args) > 2 and re.fullmatch(r"\d{15,22}", ctx.args[2]) else str(ctx.channel_id or "")
    if not cid.isdigit():
        return ["Channel ID required."], "ACTIVITY HEATMAP", "Channel ID required."

    msgs = []
    before_id = None
    deadline = time.monotonic() + 15.0
    for page_idx in range(3):
        if time.monotonic() >= deadline:
            break
        params = {"limit": "100"}
        if before_id:
            params["before"] = before_id
        st, batch = _discord_req("GET", ctx.token, f"/channels/{cid}/messages", params=params, bot=ctx.bot)
        if st in (401, 403, 429):
            break
        if st != 200 or not isinstance(batch, list) or not batch:
            break
        msgs.extend(batch)
        before_id = str(batch[-1].get("id") or "")
        if len(batch) < 100 or not before_id:
            break
        if page_idx < 2 and time.monotonic() + 0.4 < deadline:
            time.sleep(0.4)

    hours = [0] * 24
    matched = 0
    for msg in msgs:
        au = str((msg.get("author") or {}).get("id") or "")
        if au != uid:
            continue
        ts_raw = str(msg.get("timestamp") or "")
        if not ts_raw:
            continue
        try:
            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            hours[dt.hour] += 1
            matched += 1
        except Exception:
            continue

    if not matched:
        return [f"Scanned {len(msgs)} messages in #{cid}: 0 from {uid}."], "ACTIVITY HEATMAP", f"No recent messages by `{uid}` in `<#{cid}>`."

    # Group into 6 x 4h blocks for readable ASCII chart and compute quietest 7h sleep trough
    buckets = []
    max_b = max(sum(hours[h : h + 4]) for h in range(0, 24, 4)) or 1
    for h in range(0, 24, 4):
        cnt = sum(hours[h : h + 4])
        bar = "#" * max(1 if cnt > 0 else 0, int(round((cnt / max_b) * 14)))
        buckets.append(f"{h:02d}-{h+3:02d} UTC | {bar:<14} ({cnt})")

    # Best consecutive 7-hour sleep window (minimum total activity)
    min_sleep_sum = 10 ** 9
    sleep_start_utc = 0
    for h0 in range(24):
        s = sum(hours[(h0 + k) % 24] for k in range(7))
        if s < min_sleep_sum:
            min_sleep_sum = s
            sleep_start_utc = h0
    # Assume typical midpoint sleep start ~01:00 local -> offset = (1 - sleep_start_utc) wrapped [-12, +14]
    inferred_offset = (1 - sleep_start_utc)
    while inferred_offset > 12:
        inferred_offset -= 24
    while inferred_offset < -11:
        inferred_offset += 24
    sign = "+" if inferred_offset >= 0 else ""

    peak_hr = max(range(24), key=lambda h: hours[h])
    lines = [
        f"User #{uid} | Sample: {matched} msg(s) / {len(msgs)} scanned",
        f"Peak Hour UTC : {peak_hr:02d}:00 | Quietest 7h: {sleep_start_utc:02d}:00-{(sleep_start_utc+7)%24:02d}:00 UTC",
        f"Inferred TZ   : UTC{sign}{inferred_offset}:00 (approx sleep-trough inference)",
    ] + buckets
    return lines, "ACTIVITY HEATMAP", "\n".join(lines[:10])


def handle_badges(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}badges <user_id>"
        return [usage], "BADGE & FLAG PARSER", usage
    m = re.search(r"(\d{15,22})", ctx.args[1])
    if not m:
        return ["Invalid user ID."], "BADGES", "Invalid user ID."
    uid = m.group(1)

    cp, prof = _discord_req("GET", ctx.token, f"/users/{uid}/profile", bot=ctx.bot)
    uobj = prof.get("user") if (cp == 200 and isinstance(prof, dict) and isinstance(prof.get("user"), dict)) else None
    if not uobj:
        cu, u = _discord_req("GET", ctx.token, f"/users/{uid}", bot=ctx.bot)
        if cu != 200 or not isinstance(u, dict):
            return [f"Could not load user {uid} (HTTP {cp or cu})."], "BADGES", f"User lookup failed (HTTP {cp or cu})."
        uobj = u
        prof = {}

    pflags = int(uobj.get("public_flags") or 0)
    decoded = [name for name, bit in _PUBLIC_FLAGS if (pflags & bit) == bit]
    nitro = _NITRO_TYPES.get(int(prof.get("premium_type") or 0), "None")
    psince = str(prof.get("premium_since") or "")[:10]
    api_badges = [ascii_clean(b.get("id") or b.get("description")) for b in (prof.get("badges") or []) if isinstance(b, dict)]

    lines = [
        f"User         : {ascii_clean(uobj.get('username'))} ({uid})",
        f"Public Flags : {pflags} -> {', '.join(decoded) or 'None'}",
        f"Nitro        : {nitro}" + (f" (since {psince})" if psince else ""),
        f"Profile Badges: {', '.join(api_badges) or 'None'}",
    ]
    return lines, "PROFILE FLAGS & BADGES", "\n".join(lines)


def handle_inviteresolve(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}inviteresolve <invite_code_or_url>"
        return [usage], "INVITE RESOLVER", usage
    code = re.sub(r"[^A-Za-z0-9\-]", "", ctx.args[1].strip().rstrip("/").split("/")[-1].split("?")[0])
    if not code:
        return ["Invalid invite code."], "INVITE RESOLVER", "Invalid invite code."

    st, data = (0, {})
    if ctx.token and ctx.token != "YOUR_TOKEN_HERE":
        st, data = _discord_req("GET", ctx.token, f"/invites/{code}", params={"with_counts": "true", "with_expiration": "true"}, bot=ctx.bot)
    if st != 200 or not isinstance(data, dict) or not data.get("guild"):
        try:
            r = requests.get(f"https://discord.com/api/v10/invites/{code}?with_counts=true&with_expiration=true", headers={"User-Agent": DEFAULT_UA}, timeout=8)
            if r.status_code == 200:
                data = r.json()
                st = 200
        except Exception:
            pass
    if st != 200 or not isinstance(data, dict):
        return [f"Could not resolve invite '{code}' (HTTP {st})."], "INVITE RESOLVER", f"Failed to resolve `{code}` (HTTP {st})."

    g = data.get("guild") or {}
    features = ", ".join(g.get("features") or []) or "None"
    lines = [
        f"Guild   : {ascii_clean(g.get('name'))} ({g.get('id')})",
        f"Vanity  : {g.get('vanity_url_code') or 'None'} | Boosts: {int(g.get('premium_subscription_count') or 0)}",
        f"Members : {int(data.get('approximate_member_count') or 0):,} total | {int(data.get('approximate_presence_count') or 0):,} online",
        f"Desc    : {clamp_text(g.get('description') or 'None', 110)}",
        f"Features: {clamp_text(features, 110)}",
    ]
    return lines, f"RESOLVE INVITE: {code}", "\n".join(lines)


def _on_user_update(payload, bot, token):
    if not isinstance(payload, dict) or not payload.get("id"):
        return
    if str(read_config().get("osint_track_history") or "true").lower() == "false":
        return
    uid = str(payload["id"])
    if payload.get("username"):
        _record_user_field(uid, "username", str(payload["username"]))
    if payload.get("global_name"):
        _record_user_field(uid, "global_name", str(payload["global_name"]))
    if payload.get("avatar"):
        _record_user_field(uid, "avatar", discord_cdn_avatar(uid, payload["avatar"], size=512))


def _on_guild_member_update(payload, bot, token):
    if not isinstance(payload, dict):
        return
    if str(read_config().get("osint_track_history") or "true").lower() == "false":
        return
    u = payload.get("user") or {}
    uid = str(u.get("id") or "")
    if not uid:
        return
    if u.get("username"):
        _record_user_field(uid, "username", str(u["username"]))
    if payload.get("nick"):
        _record_user_field(uid, "nick", str(payload["nick"]))
    if u.get("avatar"):
        _record_user_field(uid, "avatar", discord_cdn_avatar(uid, u["avatar"], size=512))


def setup(registry):
    registry.register_command("snowflake", handle_snowflake, aliases=["sf", "idinfo"], desc="Decode creation timestamp, worker ID, and process ID from any Discord ID.", usage=".snowflake <id>", category="osint")
    registry.register_command("userhist", handle_userhist, aliases=["uhist", "namehist"], desc="View logged username, display name, and avatar history for a user.", usage=".userhist <user_id>", category="osint")
    registry.register_command("heatmap", handle_heatmap, aliases=["tzinfer", "activehours"], desc="Analyze message timestamps to build an activity heatmap & infer timezone.", usage=".heatmap <user_id> [channel_id]", category="osint")
    registry.register_command("badges", handle_badges, aliases=["flags", "profileflags"], desc="Decode Discord public_flags, Nitro tier, and profile badges.", usage=".badges <user_id>", category="osint")
    registry.register_command("inviteresolve", handle_inviteresolve, aliases=["gresolve"], desc="Resolve invite code to server description, boosts, vanity, and features.", usage=".inviteresolve <code_or_url>", category="osint")
    registry.register_hook("on_user_update", _on_user_update)
    registry.register_hook("on_guild_member_update", _on_guild_member_update)
