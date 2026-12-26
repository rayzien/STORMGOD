"""
cogs/c-recon.py — Server & Channel Reconnaissance cog for STORM GOD.
Commands: .perms, .hiddenchannels, .roles, .steal (owner), .srvbanner, .vctrack, .botdetect, .webhookinfo, .inviteinfo, .acttrack
Hooks: on_voice_state_update, on_presence_update
"""

import base64
from collections import deque
import re
import threading
from urllib.parse import urlparse

import requests

from cogs._shared import DEFAULT_UA, ascii_clean, clamp_text, safe_public_get, utc_now_str
from utils import discord_http_request, extract_channels_from_session, extract_guilds_from_session, get_registered_discord_bot, get_self_id, read_config, write_config

COG = {
    "name": "c-recon",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "Channel permissions, hidden channels, role hierarchy, emoji/sticker stealer, server assets, VC/activity trackers, bot detector, webhook & invite inspectors.",
    "enabled": True,
}

_LOCK = threading.RLock()
_VC_LOG = deque(maxlen=60)
_ACT_LOG = deque(maxlen=60)

_PERM_FLAGS = [
    ("ADMINISTRATOR", 1 << 3),
    ("VIEW_AUDIT_LOG", 1 << 7),
    ("MANAGE_GUILD", 1 << 5),
    ("MANAGE_ROLES", 1 << 28),
    ("MANAGE_CHANNELS", 1 << 4),
    ("KICK_MEMBERS", 1 << 1),
    ("BAN_MEMBERS", 1 << 2),
    ("VIEW_CHANNEL", 1 << 10),
    ("SEND_MESSAGES", 1 << 11),
    ("MANAGE_MESSAGES", 1 << 13),
    ("EMBED_LINKS", 1 << 14),
    ("ATTACH_FILES", 1 << 15),
    ("READ_MESSAGE_HISTORY", 1 << 16),
    ("MENTION_EVERYONE", 1 << 17),
    ("USE_EXTERNAL_EMOJIS", 1 << 18),
    ("CONNECT", 1 << 20),
    ("SPEAK", 1 << 21),
    ("MUTE_MEMBERS", 1 << 22),
    ("MOVE_MEMBERS", 1 << 24),
    ("MANAGE_WEBHOOKS", 1 << 29),
    ("MANAGE_EMOJIS", 1 << 30),
]

_VERIF_LEVELS = {0: "None", 1: "Low", 2: "Medium", 3: "High", 4: "Highest"}


def _discord_req(method: str, token: str, path: str, params=None, body=None, bot=None):
    if not token or token == "YOUR_TOKEN_HERE":
        return 401, {"message": "No Discord token configured"}
    try:
        url = f"https://discord.com/api/v10{path}"
        r = discord_http_request(
            method.upper(),
            url,
            token,
            content_type=("application/json" if body is not None else None),
            bot=bot,
            params=params,
            json=body,
            respect_cooldown=True,
            max_wait=4.0,
            timeout=10,
        )
        if r.status_code == 204 or not (getattr(r, "text", "") or "").strip():
            return r.status_code, {}
        data = r.json() if "json" in (r.headers.get("Content-Type") or "").lower() else {}
        return r.status_code, data
    except Exception as e:
        return 0, {"message": str(e)}


def _compute_channel_perms(guild: dict, roles: list, member: dict, channel: dict) -> int:
    uid = str((member.get("user") or {}).get("id") or member.get("id") or "")
    if uid and str(guild.get("owner_id") or "") == uid:
        return ~0 & ((1 << 53) - 1)

    gid = str(guild.get("id") or "")
    role_map = {str(r.get("id")): int(r.get("permissions") or 0) for r in roles if isinstance(r, dict)}
    base = role_map.get(gid, 0)
    member_roles = [str(rid) for rid in (member.get("roles") or [])]
    for rid in member_roles:
        base |= role_map.get(rid, 0)

    if base & (1 << 3):  # ADMINISTRATOR
        return ~0 & ((1 << 53) - 1)

    overwrites = channel.get("permission_overwrites") or []
    ow_map = {str(o.get("id")): o for o in overwrites if isinstance(o, dict)}

    # 1. @everyone overwrite
    if gid in ow_map:
        base &= ~int(ow_map[gid].get("deny") or 0)
        base |= int(ow_map[gid].get("allow") or 0)

    # 2. Role overwrites combined
    role_allow = 0
    role_deny = 0
    for rid in member_roles:
        if rid in ow_map and rid != gid:
            role_allow |= int(ow_map[rid].get("allow") or 0)
            role_deny |= int(ow_map[rid].get("deny") or 0)
    base = (base & ~role_deny) | role_allow

    # 3. Member overwrite
    if uid and uid in ow_map:
        base &= ~int(ow_map[uid].get("deny") or 0)
        base |= int(ow_map[uid].get("allow") or 0)

    return base


def _decode_perm_names(bits: int) -> list:
    if bits & (1 << 3):
        return ["ADMINISTRATOR (ALL PERMISSIONS)"]
    return [name for name, mask in _PERM_FLAGS if (bits & mask) == mask]


def _resolve_guild_roles_member(token: str, gid: str, uid: str, bot=None):
    reg_bot = bot or get_registered_discord_bot(token)
    gw_guild = None
    if reg_bot is not None:
        for g in extract_guilds_from_session(getattr(getattr(reg_bot, "gateway", None), "session", None)):
            if str(g.get("id")) == str(gid):
                gw_guild = g
                break
    if gw_guild:
        cg, guild = 200, gw_guild
    else:
        cg, guild = _discord_req("GET", token, f"/guilds/{gid}", bot=bot)
    cr, roles = _discord_req("GET", token, f"/guilds/{gid}/roles", bot=bot)
    cm, member = _discord_req("GET", token, f"/guilds/{gid}/members/{uid}", bot=bot)
    if cg != 200 or not isinstance(guild, dict):
        return None, None, None, f"Guild HTTP {cg}"
    if cr != 200 or not isinstance(roles, list):
        roles = []
    if cm != 200 or not isinstance(member, dict):
        member = {"user": {"id": uid}, "roles": []}
    return guild, roles, member, ""


def handle_perms(ctx):
    cid = str(ctx.channel_id or "")
    uid = ""
    gid = str(ctx.guild_id or "")
    explicit_cid = False
    for a in ctx.args[1:]:
        um = re.fullmatch(r"<@!?(\d{15,22})>", a.strip())
        cm = re.fullmatch(r"<#(\d{15,22})>", a.strip())
        if um:
            uid = um.group(1)
        elif cm:
            cid = cm.group(1)
            explicit_cid = True
        else:
            m = re.search(r"(\d{15,22})", a)
            if m and not explicit_cid and a == ctx.args[1]:
                cid = m.group(1)
                explicit_cid = True
            elif m:
                uid = m.group(1)
    uid = uid or (get_self_id(ctx.token) or str(ctx.author_id or ""))

    if not gid.isdigit():
        c_ch, ch_info = _discord_req("GET", ctx.token, f"/channels/{cid}", bot=ctx.bot)
        if c_ch == 200 and isinstance(ch_info, dict) and ch_info.get("guild_id"):
            gid = str(ch_info["guild_id"])
        else:
            return ["Channel ID must belong to a server."], "PERMISSIONS", "Run inside a guild channel or pass channel ID."

    cc, channels = _discord_req("GET", ctx.token, f"/guilds/{gid}/channels", bot=ctx.bot)
    target_ch = next((c for c in (channels if isinstance(channels, list) else []) if str(c.get("id")) == cid), None)
    if not target_ch:
        c2, ch_obj = _discord_req("GET", ctx.token, f"/channels/{cid}", bot=ctx.bot)
        target_ch = ch_obj if c2 == 200 and isinstance(ch_obj, dict) else {"id": cid, "name": cid, "permission_overwrites": []}

    guild, roles, member, err = _resolve_guild_roles_member(ctx.token, gid, uid, bot=ctx.bot)
    if err:
        return [f"Failed to load permissions: {err}"], "PERMISSIONS", err
    bits = _compute_channel_perms(guild, roles, member, target_ch)
    names = _decode_perm_names(bits)
    lines = [
        f"Guild   : {ascii_clean(guild.get('name', gid))} ({gid})",
        f"Channel : #{ascii_clean(target_ch.get('name', cid))} ({cid})",
        f"User ID : {uid} | Bitmask: {bits}",
        "Granted : " + (", ".join(names) or "NONE"),
    ]
    return lines, "CHANNEL PERMISSIONS", f"#{ascii_clean(target_ch.get('name', cid))}: `{', '.join(names) or 'NONE'}`"


def handle_hiddenchannels(ctx):
    gid = (ctx.args[1] if len(ctx.args) > 1 and ctx.args[1].isdigit() else str(ctx.guild_id or "")).strip()
    if not gid.isdigit():
        return [f"Usage: {ctx.prefix}hiddenchannels <guild_id>"], "HIDDEN CHANNELS", f"Usage: `{ctx.prefix}hiddenchannels <guild_id>`"
    uid = get_self_id(ctx.token) or str(ctx.author_id or "")
    guild, roles, member, err = _resolve_guild_roles_member(ctx.token, gid, uid, bot=ctx.bot)
    if err:
        return [f"Failed: {err}"], "HIDDEN CHANNELS", err
    cc, channels = _discord_req("GET", ctx.token, f"/guilds/{gid}/channels", bot=ctx.bot)
    if cc != 200 or not isinstance(channels, list):
        return [f"Could not fetch channels (HTTP {cc})."], "HIDDEN CHANNELS", f"Channels fetch HTTP {cc}."

    hidden = []
    for ch in channels:
        if not isinstance(ch, dict):
            continue
        bits = _compute_channel_perms(guild, roles, member, ch)
        if not (bits & (1 << 10)):  # VIEW_CHANNEL
            hidden.append(ch)
    if not hidden:
        return [f"No hidden channels found in {ascii_clean(guild.get('name', gid))}."], "HIDDEN CHANNELS", "No hidden channels detected."
    lines = [f"Found {len(hidden)} hidden channel(s) in {ascii_clean(guild.get('name', gid))}:"]
    for ch in hidden[:20]:
        lines.append(f"- #{ascii_clean(ch.get('name', ch.get('id')))} (id={ch.get('id')}, type={ch.get('type')})")
    return lines, f"HIDDEN CHANNELS ({len(hidden)})", "\n".join(lines[:15])


def handle_roles(ctx):
    gid = (ctx.args[1] if len(ctx.args) > 1 and ctx.args[1].isdigit() else str(ctx.guild_id or "")).strip()
    if not gid.isdigit():
        return [f"Usage: {ctx.prefix}roles <guild_id>"], "ROLE HIERARCHY", f"Usage: `{ctx.prefix}roles <guild_id>`"
    cr, roles = _discord_req("GET", ctx.token, f"/guilds/{gid}/roles", bot=ctx.bot)
    if cr != 200 or not isinstance(roles, list):
        return [f"Failed to load roles (HTTP {cr})."], "ROLE HIERARCHY", f"Roles fetch HTTP {cr}."

    cm, members = _discord_req("GET", ctx.token, f"/guilds/{gid}/members", params={"limit": "1000"}, bot=ctx.bot)
    counts = {}
    if cm == 200 and isinstance(members, list):
        for mb in members:
            for rid in (mb.get("roles") or []):
                counts[str(rid)] = counts.get(str(rid), 0) + 1

    sorted_roles = sorted([r for r in roles if isinstance(r, dict)], key=lambda x: int(x.get("position") or 0), reverse=True)
    lines = [f"Roles ({len(sorted_roles)} total):"]
    for r in sorted_roles[:20]:
        col = f"#{int(r.get('color') or 0):06X}"
        cnt = counts.get(str(r.get("id")), "?")
        lines.append(f"[{r.get('position', 0):>2}] {ascii_clean(r.get('name'))} | {col} | members={cnt}")
    return lines, "ROLE HIERARCHY", "\n".join(lines[:12])


def _download_cdn_asset(url: str):
    host = (urlparse(url).hostname or "").lower()
    if host not in ("cdn.discordapp.com", "media.discordapp.net"):
        return False, b"", ""
    ok, meta, data = safe_public_get(url, max_bytes=2_000_000, as_bytes=True)
    if not ok or not data:
        return False, b"", ""
    ctype = str((meta.get("headers") or {}).get("Content-Type") or "image/png").split(";")[0].strip()
    return True, data, ctype


def handle_steal(ctx):
    if len(ctx.args) < 2 and not (ctx.message or {}).get("referenced_message"):
        usage = f"Usage: {ctx.prefix}steal <:emoji:id|emoji_id> [target_guild_id] [name]"
        return [usage], "EMOJI/STICKER STEALER", usage

    target_gid = str(ctx.guild_id or "")
    custom_name = ""
    raw_target = " ".join(ctx.args[1:]).strip()
    emoji_match = re.search(r"<(a?):([A-Za-z0-9_]+):(\d{15,22})>", raw_target)
    sticker_id = ""
    emoji_id = ""
    animated = False

    if emoji_match:
        animated = emoji_match.group(1) == "a"
        custom_name = emoji_match.group(2)
        emoji_id = emoji_match.group(3)
        rest = [t for t in ctx.args[2:] if t.strip()]
        if rest and re.fullmatch(r"\d{15,22}", rest[0]):
            target_gid = rest[0]
            if len(rest) > 1:
                custom_name = rest[1]
        elif rest:
            custom_name = rest[0]
    else:
        ref = (ctx.message or {}).get("referenced_message") or {}
        stickers = ref.get("sticker_items") or ref.get("stickers") or []
        if stickers and isinstance(stickers[0], dict):
            sticker_id = str(stickers[0].get("id") or "")
            custom_name = ascii_clean(stickers[0].get("name") or f"sticker_{sticker_id[:6]}")
        elif len(ctx.args) > 1 and re.fullmatch(r"\d{15,22}", ctx.args[1]):
            emoji_id = ctx.args[1]
            if len(ctx.args) > 2 and re.fullmatch(r"\d{15,22}", ctx.args[2]):
                target_gid = ctx.args[2]
                custom_name = ctx.args[3] if len(ctx.args) > 3 else f"stolen_{emoji_id[-4:]}"
            else:
                custom_name = ctx.args[2] if len(ctx.args) > 2 else f"stolen_{emoji_id[-4:]}"

    if not target_gid.isdigit():
        return ["Specify a target server ID or run inside a server."], "STEALER", "Target guild ID required."

    if emoji_id:
        ext = "gif" if animated else "png"
        cdn_url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=128"
        ok, img_bytes, ctype = _download_cdn_asset(cdn_url)
        if not ok:
            return [f"Could not download emoji from {cdn_url}"], "STEALER", "Failed to download emoji asset."
        b64 = base64.b64encode(img_bytes).decode("ascii")
        safe_name = re.sub(r"[^A-Za-z0-9_]", "", custom_name or "stolen")[:32] or "stolen"
        code, res = _discord_req(
            "POST",
            ctx.token,
            f"/guilds/{target_gid}/emojis",
            body={"name": safe_name, "image": f"data:{ctype};base64,{b64}", "roles": []},
            bot=ctx.bot,
        )
        if code in (200, 201) and isinstance(res, dict):
            return [f"Uploaded :{safe_name}: (id={res.get('id')}) to guild {target_gid}"], "EMOJI STOLEN", f"Uploaded emoji `:{safe_name}:` to server `{target_gid}`."
        return [f"Upload failed (HTTP {code}): {res.get('message', '')}"], "STEALER", f"Upload failed (HTTP {code}): {res.get('message', '')}"

    if sticker_id:
        cdn_url = f"https://cdn.discordapp.com/stickers/{sticker_id}.png"
        return [f"Sticker CDN: {cdn_url}", "Upload requires MANAGE_EXPRESSIONS on target server."], "STICKER EXTRACTED", cdn_url

    return ["Provide <:emoji:id>, emoji ID, or reply to a sticker."], "STEALER", "No emoji or sticker target detected."


def handle_srvbanner(ctx):
    gid = (ctx.args[1] if len(ctx.args) > 1 and ctx.args[1].isdigit() else str(ctx.guild_id or "")).strip()
    if not gid.isdigit():
        return [f"Usage: {ctx.prefix}srvbanner <guild_id>"], "SERVER ASSETS", f"Usage: `{ctx.prefix}srvbanner <guild_id>`"
    cg, g = _discord_req("GET", ctx.token, f"/guilds/{gid}", bot=ctx.bot)
    if cg != 200 or not isinstance(g, dict):
        return [f"Guild fetch failed (HTTP {cg})."], "SERVER ASSETS", f"Failed to load guild `{gid}` (HTTP {cg})."
    lines = [f"Guild: {ascii_clean(g.get('name', gid))} ({gid})"]
    urls = []
    for field, folder in [("icon", "icons"), ("banner", "banners"), ("splash", "splashes"), ("discovery_splash", "discovery-splashes")]:
        h = g.get(field)
        if h:
            ext = "gif" if str(h).startswith("a_") else "png"
            u = f"https://cdn.discordapp.com/{folder}/{gid}/{h}.{ext}?size=2048"
            lines.append(f"{field.title():<10}: {u}")
            urls.append(u)
    if not urls:
        lines.append("No custom icon, banner, or splash set.")
    return lines, "SERVER ASSETS", "\n".join(urls) or lines[-1]


def _manage_watch_list(ctx, cfg_key: str, label: str, log_deque: deque):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "log"
    raw = str(read_config().get(cfg_key) or "")
    watched = {x.strip() for x in raw.split(",") if x.strip()}
    if sub == "add" and len(ctx.args) > 2:
        m = re.search(r"(\d{15,22})", ctx.args[2])
        if not m:
            return [f"Invalid ID."], label, "Provide valid user ID."
        watched.add(m.group(1))
        write_config({cfg_key: ",".join(sorted(watched))})
        return [f"Added {m.group(1)} to {label}. Watching {len(watched)} user(s)."], label, f"Now tracking `{m.group(1)}` ({label})."
    if sub in ("del", "remove", "rm") and len(ctx.args) > 2:
        m = re.search(r"(\d{15,22})", ctx.args[2])
        if m:
            watched.discard(m.group(1))
            write_config({cfg_key: ",".join(sorted(watched))})
        return [f"Updated {label}. Watching {len(watched)} user(s)."], label, f"Updated watch list ({len(watched)} tracked)."
    if sub == "list":
        return [f"Watched IDs ({len(watched)}): {', '.join(sorted(watched)) or 'none'}"], label, f"Watched: `{', '.join(sorted(watched)) or 'none'}`"
    with _LOCK:
        items = list(log_deque)
    lines = list(reversed(items))[:12] or [f"No {label} events recorded yet. Watched: {len(watched)} user(s)."]
    return lines, label, "\n".join(lines[:6])


def handle_vctrack(ctx):
    return _manage_watch_list(ctx, "recon_watch_vc_ids", "VC TRACKER", _VC_LOG)


def handle_acttrack(ctx):
    return _manage_watch_list(ctx, "recon_watch_act_ids", "ACTIVITY TRACKER", _ACT_LOG)


def handle_botdetect(ctx):
    gid = (ctx.args[1] if len(ctx.args) > 1 and ctx.args[1].isdigit() else str(ctx.guild_id or "")).strip()
    if not gid.isdigit():
        return [f"Usage: {ctx.prefix}botdetect <guild_id>"], "BOT DETECTOR", f"Usage: `{ctx.prefix}botdetect <guild_id>`"
    cm, members = _discord_req("GET", ctx.token, f"/guilds/{gid}/members", params={"limit": "1000"}, bot=ctx.bot)
    if cm != 200 or not isinstance(members, list):
        return [f"Member scan unavailable (HTTP {cm})."], "BOT DETECTOR", f"Could not scan members (HTTP {cm})."
    bots = []
    humans = 0
    for mb in members:
        u = mb.get("user") or {}
        if u.get("bot"):
            bots.append(f"{ascii_clean(u.get('username'))} ({u.get('id')})")
        else:
            humans += 1
    lines = [f"Scanned : {len(members)} | Humans: {humans} | Bots: {len(bots)}"]
    lines.extend(f"BOT: {b}" for b in bots[:18])
    return lines, f"BOT DETECTOR ({len(bots)})", f"Detected `{len(bots)}` bot(s) and `{humans}` human account(s)."


def _fetch_webhook_url(url: str):
    parsed = urlparse(str(url or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ("discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"):
        return False, {"message": "Only official HTTPS Discord webhook URLs are permitted."}
    if "/webhooks/" not in parsed.path:
        return False, {"message": "Invalid webhook URL path."}
    try:
        r = requests.get(url.strip().split("?")[0], headers={"User-Agent": DEFAULT_UA}, timeout=8)
        if r.status_code != 200:
            return False, {"message": f"HTTP {r.status_code}"}
        return True, r.json()
    except Exception as e:
        return False, {"message": str(e)}


def handle_webhookinfo(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}webhookinfo <discord_webhook_url>"
        return [usage], "WEBHOOK INSPECTOR", usage
    ok, data = _fetch_webhook_url(ctx.args[1])
    if not ok or not isinstance(data, dict):
        return [f"Webhook lookup failed: {data.get('message', '')}"], "WEBHOOK INSPECTOR", f"Lookup failed: {data.get('message', '')}"
    lines = [
        f"ID      : {data.get('id')}",
        f"Name    : {ascii_clean(data.get('name'))}",
        f"Guild   : {data.get('guild_id') or 'N/A'} | Channel: {data.get('channel_id') or 'N/A'}",
        f"Avatar  : {data.get('avatar') or 'None'}",
    ]
    return lines, "WEBHOOK INFO", "\n".join(lines)


def handle_inviteinfo(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}inviteinfo <invite_code_or_url>"
        return [usage], "INVITE INSPECTOR", usage
    raw = ctx.args[1].strip().rstrip("/")
    code = raw.split("/")[-1].split("?")[0]
    code = re.sub(r"[^A-Za-z0-9\-]", "", code)
    if not code:
        return ["Invalid invite code."], "INVITE INSPECTOR", "Invalid invite code."
    st, data = (0, {})
    if ctx.token and ctx.token != "YOUR_TOKEN_HERE":
        st, data = _discord_req("GET", ctx.token, f"/invites/{code}", params={"with_counts": "true", "with_expiration": "true"}, bot=ctx.bot)
    if st != 200 or not isinstance(data, dict) or not data.get("guild"):
        # Public unauthenticated fallback for Discord public invites
        try:
            r = requests.get(f"https://discord.com/api/v10/invites/{code}?with_counts=true&with_expiration=true", headers={"User-Agent": DEFAULT_UA}, timeout=8)
            if r.status_code == 200:
                data = r.json()
                st = 200
        except Exception:
            pass
    if st != 200 or not isinstance(data, dict):
        return [f"Invite '{code}' unavailable (HTTP {st})."], "INVITE INSPECTOR", f"Invite `{code}` invalid or expired (HTTP {st})."
    g = data.get("guild") or {}
    online = int(data.get("approximate_presence_count") or 0)
    total = int(data.get("approximate_member_count") or 0)
    verif = _VERIF_LEVELS.get(g.get("verification_level"), str(g.get("verification_level", "?")))
    lines = [
        f"Server  : {ascii_clean(g.get('name'))} ({g.get('id')})",
        f"Members : {total:,} total | {online:,} online",
        f"Verify  : {verif} | Code: {data.get('code', code)}",
    ]
    return lines, f"INVITE: {code}", "\n".join(lines)


def _on_voice_state_update(payload, bot, token):
    if not isinstance(payload, dict):
        return
    uid = str(payload.get("user_id") or (payload.get("member") or {}).get("user", {}).get("id") or "")
    if not uid:
        return
    watched = {x.strip() for x in str(read_config().get("recon_watch_vc_ids") or "").split(",") if x.strip()}
    if not watched or uid not in watched:
        return
    cid = str(payload.get("channel_id") or "LEFT")
    gid = str(payload.get("guild_id") or "")
    entry = f"[{utc_now_str()}] UID {uid} -> VC {cid} (guild {gid})"
    with _LOCK:
        _VC_LOG.append(entry)
    try:
        from web_server import record_activity
        record_activity("VCTRACK", f"User {uid} VC -> {cid}", f"Guild {gid}", "INFO")
    except Exception:
        pass


def _on_presence_update(payload, bot, token):
    if not isinstance(payload, dict):
        return
    user = payload.get("user") or {}
    uid = str(user.get("id") or "")
    if not uid:
        return
    watched = {x.strip() for x in str(read_config().get("recon_watch_act_ids") or "").split(",") if x.strip()}
    if not watched or uid not in watched:
        return
    st = str(payload.get("status") or "unknown")
    acts = [ascii_clean(a.get("name")) for a in (payload.get("activities") or []) if isinstance(a, dict) and a.get("name")]
    entry = f"[{utc_now_str()}] {uid} status={st} activity={', '.join(acts) or 'none'}"
    with _LOCK:
        _ACT_LOG.append(entry)


def setup(registry):
    registry.register_command("perms", handle_perms, aliases=["permissions"], desc="View exact effective channel permissions.", usage=".perms [channel_id] [user_id]", category="modular")
    registry.register_command("hiddenchannels", handle_hiddenchannels, aliases=["hiddenc", "scanhidden"], desc="Scan guild channels hidden from current view permissions.", usage=".hiddenchannels [guild_id]", category="modular")
    registry.register_command("roles", handle_roles, aliases=["rolelist"], desc="Display role hierarchy, hex colors, and member counts.", usage=".roles [guild_id]", category="modular")
    registry.register_command("steal", handle_steal, aliases=["stealemoji", "yoink"], desc="Copy custom emoji/sticker CDN assets into target guild.", usage=".steal <:emoji:id> [guild_id] [name]", owner_only=True, category="modular")
    registry.register_command("srvbanner", handle_srvbanner, aliases=["guildassets", "splash"], desc="Fetch server icon, banner, and splash CDN URLs.", usage=".srvbanner [guild_id]", category="modular")
    registry.register_command("vctrack", handle_vctrack, aliases=["trackvc"], desc="Track when watched friends join or leave voice channels.", usage=".vctrack <add id|del id|list|log>", category="modular")
    registry.register_command("botdetect", handle_botdetect, aliases=["bots", "scanbots"], desc="Scan guild member list to classify bots vs human accounts.", usage=".botdetect [guild_id]", category="modular")
    registry.register_command("webhookinfo", handle_webhookinfo, aliases=["whinfo"], desc="Inspect Discord webhook metadata safely.", usage=".webhookinfo <webhook_url>", category="modular")
    registry.register_command("inviteinfo", handle_inviteinfo, aliases=["invinfo", "inspectinvite"], desc="Inspect a Discord invite code without joining.", usage=".inviteinfo <code_or_url>", category="modular")
    registry.register_command("acttrack", handle_acttrack, aliases=["activitytrack"], desc="Log online/offline status & game activity changes for watched IDs.", usage=".acttrack <add id|del id|list|log>", category="modular")
    registry.register_hook("on_voice_state_update", _on_voice_state_update)
    registry.register_hook("on_presence_update", _on_presence_update)
