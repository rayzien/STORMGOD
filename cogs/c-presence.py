"""
cogs/c-presence.py — Custom Rich Presence cog for STORM GOD.
Commands: .rp, .playing, .streaming, .listening, .watching (owner-only).
"""

import time

from cogs._shared import ascii_clean, clamp_text
from utils import read_config, write_config

COG = {
    "name": "c-presence",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "Custom Discord Rich Presence (Playing, Streaming, Listening, Watching with buttons & timestamps).",
    "enabled": True,
}

_TYPE_MAP = {
    "playing": 0,
    "play": 0,
    "game": 0,
    "streaming": 1,
    "stream": 1,
    "listening": 2,
    "listen": 2,
    "watching": 3,
    "watch": 3,
    "competing": 5,
}


def _send_presence(ctx, activity: dict = None, status: str = "online"):
    gw = getattr(ctx.bot, "gateway", None) if ctx.bot is not None else None
    activities = [activity] if activity else []
    payload = {
        "op": 3,
        "d": {
            "since": 0,
            "activities": activities,
            "status": status,
            "afk": status == "idle",
        },
    }
    if gw is not None and callable(getattr(gw, "send", None)):
        gw.send(payload)
        return True
    return False


def _apply_presence(ctx, mode: str, raw_body: str):
    cfg = read_config()
    mode_l = str(mode or "playing").strip().lower()
    if mode_l in ("clear", "off", "reset", "none"):
        sent = _send_presence(ctx, None, status="online")
        if not sent:
            return ["Gateway socket offline; cannot clear presence."], "RICH PRESENCE", "Gateway socket is offline."
        return ["Rich Presence cleared."], "RICH PRESENCE CLEARED", "Rich Presence cleared."

    act_type = _TYPE_MAP.get(mode_l, 0)
    parts = [p.strip() for p in ascii_clean(raw_body).split("|")] if raw_body.strip() else []
    name = parts[0] if parts and parts[0] else str(cfg.get("rp_default_text") or "STORM GOD Engine")
    details = ""
    btn_label = ""
    btn_url = ""
    stream_url = str(cfg.get("rp_stream_url") or "https://twitch.tv/monstercat").strip()

    rest = [p for p in parts[1:] if p]
    if act_type == 1 and rest and rest[0].startswith(("http://", "https://")):
        stream_url = rest.pop(0)
    if rest:
        if len(rest) >= 2 and rest[-1].startswith(("http://", "https://")) and len(rest) == 2:
            btn_label, btn_url = rest[0], rest[1]
        elif len(rest) >= 3 and rest[-1].startswith(("http://", "https://")):
            details = rest[0]
            btn_label, btn_url = rest[1], rest[2]
        else:
            details = rest[0]

    act = {
        "name": clamp_text(name, 128),
        "type": act_type,
        "timestamps": {"start": int(time.time() * 1000)},
    }
    if act_type == 1:
        act["url"] = stream_url
    if details:
        act["details"] = clamp_text(details, 128)
    if btn_label and btn_url:
        act["buttons"] = [clamp_text(btn_label, 32)]
        act["metadata"] = {"button_urls": [btn_url]}

    sent = _send_presence(ctx, act, status="online")
    write_config({"rp_default_type": mode_l, "rp_default_text": act["name"]})

    lines = [
        f"Type    : {mode_l.upper()} (type={act_type})",
        f"Title   : {act['name']}",
        f"Gateway : {'SENT OP 3' if sent else 'SAVED DEFAULT (gateway offline)'}",
    ]
    if details:
        lines.append(f"Details : {details}")
    if btn_label and btn_url:
        lines.append(f"Button  : [{btn_label}] -> {btn_url}")
    if act_type == 1:
        lines.append(f"Stream  : {stream_url}")
    return lines, f"RICH PRESENCE: {mode_l.upper()}", f"Presence set to **{mode_l.title()} {act['name']}**" + (" (sent live)" if sent else " (gateway offline)")


def handle_rp(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}rp <playing|streaming|listening|watching|clear> <title> [| details] [| btn | url]"
        return [usage], "RICH PRESENCE", usage
    mode = ctx.args[1].lower()
    body = " ".join(ctx.args[2:]).strip()
    if mode not in _TYPE_MAP and mode not in ("clear", "off", "reset", "none"):
        cfg = read_config()
        mode = str(cfg.get("rp_default_type") or "playing").lower()
        body = " ".join(ctx.args[1:]).strip()
    return _apply_presence(ctx, mode, body)


def handle_playing(ctx):
    return _apply_presence(ctx, "playing", " ".join(ctx.args[1:]).strip())


def handle_streaming(ctx):
    return _apply_presence(ctx, "streaming", " ".join(ctx.args[1:]).strip())


def handle_listening(ctx):
    return _apply_presence(ctx, "listening", " ".join(ctx.args[1:]).strip())


def handle_watching(ctx):
    return _apply_presence(ctx, "watching", " ".join(ctx.args[1:]).strip())


def setup(registry):
    registry.register_command("rp", handle_rp, aliases=["presence", "richpresence"], desc="Set or clear custom Rich Presence.", usage=".rp <playing|streaming|listening|watching|clear> <text>", owner_only=True, category="modular")
    registry.register_command("playing", handle_playing, desc="Set Playing Rich Presence.", usage=".playing <text> [| details]", owner_only=True, category="modular")
    registry.register_command("streaming", handle_streaming, desc="Set Streaming Rich Presence.", usage=".streaming <text> [| stream_url]", owner_only=True, category="modular")
    registry.register_command("listening", handle_listening, desc="Set Listening Rich Presence.", usage=".listening <text>", owner_only=True, category="modular")
    registry.register_command("watching", handle_watching, desc="Set Watching Rich Presence.", usage=".watching <text>", owner_only=True, category="modular")
