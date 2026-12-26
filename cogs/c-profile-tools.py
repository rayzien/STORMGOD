"""
cogs/c-profile-tools.py — Avatar, Banner, Server Icon Grabber & Profile Save/Track cog.
Commands: .av, .banner, .srvicon, .saveprofile (owner), .trackprofile (owner)
Hooks: on_user_update, on_guild_member_update, on_presence_update
"""

import re

from cogs._shared import (
    ascii_clean,
    check_and_record_profile_diff,
    clamp_text,
    discord_cdn_avatar,
    discord_cdn_banner,
    list_profile_changes,
    list_tracked_profiles,
    save_profile_record,
    set_track_profile,
)
from utils import discord_http_request, get_self_id, read_config

COG = {
    "name": "c-profile-tools",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "High-res avatar/banner/server icon grabbers plus persistent Save Profile and Track Profile alerts.",
    "enabled": True,
}


def _discord_get(token: str, path: str, bot=None):
    if not token or token == "YOUR_TOKEN_HERE":
        return 401, {"message": "No Discord token configured"}
    try:
        r = discord_http_request(
            "GET",
            f"https://discord.com/api/v10{path}",
            token,
            content_type=None,
            bot=bot,
            respect_cooldown=True,
            max_wait=4.0,
            timeout=8,
        )
        data = r.json() if "json" in (r.headers.get("Content-Type") or "").lower() else {}
        return r.status_code, data if isinstance(data, dict) else {}
    except Exception as e:
        return 0, {"message": str(e)}


def _extract_target_uid(ctx, arg_idx: int = 1) -> str:
    if len(ctx.args) > arg_idx:
        m = re.search(r"(\d{15,22})", ctx.args[arg_idx])
        if m:
            return m.group(1)
    ref = (ctx.message or {}).get("referenced_message") or {}
    ref_author = ref.get("author") or {}
    if ref_author.get("id"):
        return str(ref_author["id"])
    return str(ctx.author_id or "") or (get_self_id(ctx.token) or "")


def _cfg_cdn_size() -> int:
    try:
        sz = int(read_config().get("profile_avatar_size") or 1024)
        return sz if sz in (128, 256, 512, 1024, 2048, 4096) else 1024
    except Exception:
        return 1024


def handle_av(ctx):
    uid = _extract_target_uid(ctx)
    if not uid.isdigit():
        return [f"Usage: {ctx.prefix}av [user_id|@mention]"], "AVATAR GRABBER", f"Usage: `{ctx.prefix}av <user_id>`"
    code, udata = _discord_get(ctx.token, f"/users/{uid}", bot=ctx.bot)
    size = _cfg_cdn_size()
    if code == 200 and isinstance(udata, dict) and udata.get("id"):
        av_url = discord_cdn_avatar(udata["id"], udata.get("avatar", ""), size=size)
        name = ascii_clean(udata.get("global_name") or udata.get("username") or uid)
        lines = [
            f"User : {name} ({uid})",
            f"Size : {size}px",
            f"URL  : {av_url}",
        ]
        return lines, f"AVATAR: {name.upper()[:28]}", av_url
    fallback = discord_cdn_avatar(uid, "", size=size)
    return [f"User ID: {uid}", f"HTTP {code}: {udata.get('message', '')}", f"Default: {fallback}"], "AVATAR GRABBER", fallback


def handle_banner(ctx):
    uid = _extract_target_uid(ctx)
    if not uid.isdigit():
        return [f"Usage: {ctx.prefix}banner [user_id|@mention]"], "BANNER GRABBER", f"Usage: `{ctx.prefix}banner <user_id>`"
    code, udata = _discord_get(ctx.token, f"/users/{uid}", bot=ctx.bot)
    if code != 200 or not udata.get("id"):
        return [f"Could not fetch user {uid} (HTTP {code})."], "BANNER GRABBER", f"Lookup failed for `{uid}` (HTTP {code})."
    size = _cfg_cdn_size()
    ban_hash = udata.get("banner") or ""
    if ban_hash:
        url = discord_cdn_banner(uid, ban_hash, size=size)
        name = ascii_clean(udata.get("global_name") or udata.get("username") or uid)
        lines = [f"User   : {name} ({uid})", f"Size   : {size}px", f"Banner : {url}"]
        return lines, f"BANNER: {name.upper()[:28]}", url
    color = udata.get("accent_color")
    hex_c = f"#{color:06x}" if isinstance(color, int) else "None"
    return [f"User {uid} has no banner image.", f"Accent color: {hex_c}"], "BANNER GRABBER", f"User `{uid}` has no custom banner (accent: `{hex_c}`)."


def handle_srvicon(ctx):
    gid = ""
    if len(ctx.args) > 1:
        m = re.search(r"(\d{15,22})", ctx.args[1])
        if m:
            gid = m.group(1)
    gid = gid or str(ctx.guild_id or "")
    if not gid.isdigit():
        return [f"Usage: {ctx.prefix}srvicon [server_id]"], "SERVER ICON", f"Usage: `{ctx.prefix}srvicon <server_id>`"
    code, gdata = _discord_get(ctx.token, f"/guilds/{gid}", bot=ctx.bot)
    if code != 200 or not gdata.get("id"):
        return [f"Guild {gid} fetch failed (HTTP {code})."], "SERVER ICON", f"Could not load guild `{gid}` (HTTP {code})."
    size = _cfg_cdn_size()
    icon_hash = gdata.get("icon") or ""
    gname = ascii_clean(gdata.get("name") or gid)
    if not icon_hash:
        return [f"Server {gname} ({gid}) has no custom icon."], "SERVER ICON", f"Server **{gname}** has no custom icon."
    ext = "gif" if str(icon_hash).startswith("a_") else "png"
    url = f"https://cdn.discordapp.com/icons/{gid}/{icon_hash}.{ext}?size={size}"
    return [f"Server : {gname} ({gid})", f"Icon   : {url}"], f"ICON: {gname.upper()[:28]}", url


def _fetch_user_snapshot(token: str, uid: str, bot=None):
    code_p, pdata = _discord_get(token, f"/users/{uid}/profile", bot=bot)
    if code_p == 200 and isinstance(pdata, dict):
        uobj = pdata.get("user") if isinstance(pdata.get("user"), dict) else pdata
        up = pdata.get("user_profile") if isinstance(pdata.get("user_profile"), dict) else {}
        if uobj.get("id"):
            merged = dict(uobj)
            merged.setdefault("bio", up.get("bio") or pdata.get("bio") or "")
            return 200, merged
    code_u, udata = _discord_get(token, f"/users/{uid}", bot=bot)
    return code_u, udata


def handle_saveprofile(ctx):
    uid = _extract_target_uid(ctx)
    if not uid.isdigit():
        return [f"Usage: {ctx.prefix}saveprofile <user_id> [note]"], "SAVE PROFILE", f"Usage: `{ctx.prefix}saveprofile <user_id>`"
    note = " ".join(ctx.args[2:]).strip() if len(ctx.args) > 2 else ""
    code, udata = _fetch_user_snapshot(ctx.token, uid, bot=ctx.bot)
    if code != 200 or not isinstance(udata, dict) or not udata.get("id"):
        msg = udata.get("message", "") if isinstance(udata, dict) else ""
        return [f"Failed to fetch Discord user {uid} (HTTP {code}): {msg}"], "SAVE PROFILE FAILED", f"Could not fetch profile for `{uid}` (HTTP {code})."
    av_url = discord_cdn_avatar(uid, udata.get("avatar", ""), size=_cfg_cdn_size())
    ban_url = discord_cdn_banner(uid, udata.get("banner", ""), size=_cfg_cdn_size()) if udata.get("banner") else ""
    ok, rec = save_profile_record({
        "user_id": uid,
        "username": udata.get("username", ""),
        "global_name": udata.get("global_name", ""),
        "avatar_url": av_url,
        "banner_url": ban_url,
        "bio": udata.get("bio", ""),
        "note": note,
    })
    if not ok:
        return [rec.get("error", "Save failed.")], "SAVE PROFILE", rec.get("error", "Save failed.")
    disp = ascii_clean(rec.get("global_name") or rec.get("username") or uid)
    return [f"Saved : {disp} ({uid})", f"Time  : {rec.get('saved_at', '')}"], "PROFILE SAVED", f"Saved profile **{disp}** (`{uid}`) to vault."


def handle_trackprofile(ctx):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "list"
    if sub == "list":
        rows = list_tracked_profiles(only_enabled=True)
        lines = [f"{r['user_id']} | {ascii_clean(r.get('label') or r.get('last_username') or '-')} | {r.get('updated_at', '')}" for r in rows[:15]] or ["No profiles currently tracked."]
        return lines, f"TRACKED PROFILES ({len(rows)})", f"Tracking `{len(rows)}` profile(s)."
    if sub in ("changes", "log", "history"):
        uid_filter = ctx.args[2] if len(ctx.args) > 2 and ctx.args[2].isdigit() else None
        rows = list_profile_changes(uid_filter, limit=12)
        lines = [f"[{r['detected_at']}] {r['user_id']} {r['field']}: {clamp_text(r['old_val'], 22)} -> {clamp_text(r['new_val'], 22)}" for r in rows] or ["No changes recorded yet."]
        return lines, "PROFILE CHANGES", f"Found `{len(rows)}` logged profile change(s)."

    turn_on = True
    uid_arg = ctx.args[1]
    if sub in ("off", "stop", "untrack", "remove") and len(ctx.args) > 2:
        turn_on = False
        uid_arg = ctx.args[2]
    m = re.search(r"(\d{15,22})", uid_arg)
    if not m:
        usage = f"Usage: {ctx.prefix}trackprofile <user_id | off <user_id> | list | changes>"
        return [usage], "TRACK PROFILE", usage
    uid = m.group(1)
    snap = {}
    if turn_on:
        code, udata = _fetch_user_snapshot(ctx.token, uid, bot=ctx.bot)
        if code != 200 or not isinstance(udata, dict):
            return [f"Could not resolve user {uid} to start tracking (HTTP {code})."], "TRACK PROFILE FAILED", f"Failed to fetch user `{uid}` (HTTP {code})."
        snap = {
            "username": udata.get("username", ""),
            "global_name": udata.get("global_name", ""),
            "avatar_url": discord_cdn_avatar(uid, udata.get("avatar", ""), size=_cfg_cdn_size()),
        }
    ok, row = set_track_profile(uid, track=turn_on, snapshot=snap)
    if not ok:
        return [row.get("error", "Track failed")], "TRACK PROFILE", row.get("error", "Track failed.")
    state_txt = "ON" if turn_on else "OFF"
    return [f"Track : {state_txt}", f"User  : {uid}"], "TRACK PROFILE", f"Profile tracking **{state_txt}** for `{uid}`."


def _on_user_update(payload, bot, token):
    if not isinstance(payload, dict) or not payload.get("id"):
        return
    uid = str(payload["id"])
    av = discord_cdn_avatar(uid, payload.get("avatar", ""), size=_cfg_cdn_size()) if "avatar" in payload else None
    check_and_record_profile_diff(
        uid,
        new_username=payload.get("username"),
        new_global_name=payload.get("global_name"),
        new_avatar=av,
    )


def _on_guild_member_update(payload, bot, token):
    if not isinstance(payload, dict):
        return
    user = payload.get("user") or {}
    uid = str(user.get("id") or "")
    if not uid:
        return
    av = discord_cdn_avatar(uid, user.get("avatar", ""), size=_cfg_cdn_size()) if "avatar" in user else None
    check_and_record_profile_diff(
        uid,
        new_username=user.get("username"),
        new_global_name=user.get("global_name"),
        new_avatar=av,
    )


def _on_presence_update(payload, bot, token):
    if not isinstance(payload, dict):
        return
    user = payload.get("user") or {}
    uid = str(user.get("id") or "")
    if not uid:
        return
    acts = payload.get("activities") or []
    act_str = str(acts[0].get("name") or "") if acts and isinstance(acts[0], dict) else ""
    check_and_record_profile_diff(
        uid,
        new_username=user.get("username"),
        new_global_name=user.get("global_name"),
        new_status=payload.get("status"),
        new_activity=act_str if acts else None,
    )


def setup(registry):
    registry.register_command("av", handle_av, aliases=["avatar", "pfp"], desc="Fetch high-res Discord user avatar URL.", usage=".av [user_id|@mention]", category="modular")
    registry.register_command("banner", handle_banner, aliases=["ubanner"], desc="Fetch high-res Discord user banner URL.", usage=".banner [user_id|@mention]", category="modular")
    registry.register_command("srvicon", handle_srvicon, aliases=["guildicon", "sicon"], desc="Fetch high-res Discord server icon URL.", usage=".srvicon [guild_id]", category="modular")
    registry.register_command("saveprofile", handle_saveprofile, aliases=["profilesave"], desc="Save a Discord user profile snapshot to the local vault.", usage=".saveprofile <user_id> [note]", owner_only=True, category="modular")
    registry.register_command("trackprofile", handle_trackprofile, aliases=["profiletrack"], desc="Track username, display name, avatar, and status changes for a user.", usage=".trackprofile <user_id|off <id>|list|changes>", owner_only=True, category="modular")
    registry.register_hook("on_user_update", _on_user_update)
    registry.register_hook("on_guild_member_update", _on_guild_member_update)
    registry.register_hook("on_presence_update", _on_presence_update)
