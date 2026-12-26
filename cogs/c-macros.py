"""
cogs/c-macros.py — Auto-React & Text Macros cog for STORM GOD.
Commands (owner-only): .macro, .autoreact
Hooks: on_message
"""

import json
import re
from urllib.parse import quote

from cogs._shared import ascii_clean, clamp_text
from utils import discord_http_request, get_self_id, read_config, safe_session_user, write_config

COG = {
    "name": "c-macros",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "Text macro template auto-expansion and automatic keyword emoji reactions.",
    "enabled": True,
}


def _discord_req(method: str, token: str, path: str, body=None, bot=None):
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
            json=body,
            respect_cooldown=True,
            max_wait=4.0,
            timeout=8,
        )
        if r.status_code == 204 or not (getattr(r, "text", "") or "").strip():
            return r.status_code, {}
        data = r.json() if "json" in (r.headers.get("Content-Type") or "").lower() else {}
        return r.status_code, data if isinstance(data, dict) else {}
    except Exception as e:
        return 0, {"message": str(e)}


def _load_map(key: str) -> dict:
    raw = str(read_config().get(key) or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k).strip().lower(): str(v).strip() for k, v in data.items() if str(k).strip() and str(v).strip()}
    except Exception:
        pass
    return {}


def _save_map(key: str, mapping: dict):
    write_config({key: json.dumps(mapping, ensure_ascii=True)})


def _split_kv(raw_text: str):
    for sep in ("=>", "->", "=", "|"):
        if sep in raw_text:
            left, right = raw_text.split(sep, 1)
            k = left.strip().lower()
            v = right.strip()
            if k and v:
                return k, v
    return "", ""


def _encode_reaction(raw_emoji: str) -> str:
    s = str(raw_emoji or "").strip()
    m = re.fullmatch(r"<a?:([A-Za-z0-9_]+):(\d+)>", s)
    if m:
        return f"{m.group(1)}:{m.group(2)}"
    return quote(s, safe="")


def handle_macro(ctx):
    macros = _load_map("macros_json")
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "list"

    if sub in ("expand", "auto") and len(ctx.args) > 2:
        mode = ctx.args[2].lower()
        val = "true" if mode in ("on", "true", "enable", "1") else "false"
        write_config({"macros_auto_expand": val})
        return [f"Auto-expand macros: {val.upper()}"], "TEXT MACROS", f"Auto-expand set to `{val.upper()}`."

    if sub == "list":
        if not macros:
            return ["No text macros configured.", f"Add one: {ctx.prefix}macro add brb => Be right back!"], "TEXT MACROS", "No text macros configured."
        lines = [f"{k} => {clamp_text(v, 54)}" for k, v in sorted(macros.items())[:20]]
        return lines, f"TEXT MACROS ({len(macros)})", f"Loaded `{len(macros)}` text macro(s)."

    if sub in ("del", "delete", "rm", "remove") and len(ctx.args) > 2:
        key = " ".join(ctx.args[2:]).strip().lower()
        if key not in macros:
            return [f"Macro not found: {ascii_clean(key)}"], "TEXT MACROS", f"Macro `{ascii_clean(key)}` not found."
        macros.pop(key, None)
        _save_map("macros_json", macros)
        return [f"Removed macro: {ascii_clean(key)}"], "TEXT MACROS", f"Deleted macro `{ascii_clean(key)}`."

    if sub == "add":
        body = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()[3:].strip()
        k, v = _split_kv(body)
        if not k or not v:
            usage = f"Usage: {ctx.prefix}macro add <shortcut> => <expanded text>"
            return [usage], "TEXT MACROS", usage
        macros[k] = v
        _save_map("macros_json", macros)
        return [f"Added: {ascii_clean(k)} => {clamp_text(v, 54)}"], "TEXT MACROS", f"Saved macro `{ascii_clean(k)}`."

    # Also allow `.macro <shortcut>` manual preview/output
    lookup = " ".join(ctx.args[1:]).strip().lower()
    if lookup in macros:
        expanded = macros[lookup]
        return [clamp_text(expanded, 180)], f"MACRO: {ascii_clean(lookup).upper()}", expanded
    usage = f"Usage: {ctx.prefix}macro <list|add key => val|del key|expand on/off|key>"
    return [usage], "TEXT MACROS", usage


def handle_autoreact(ctx):
    rules = _load_map("autoreact_json")
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "list"

    if sub == "list":
        if not rules:
            return ["No auto-react rules set.", f"Add one: {ctx.prefix}autoreact add gg => thumbsup:ID (or Unicode emoji)"], "AUTO-REACT", "No auto-react rules set."
        lines = [f"'{ascii_clean(k)}' -> {ascii_clean(v) or '[emoji]'}" for k, v in sorted(rules.items())[:20]]
        return lines, f"AUTO-REACT ({len(rules)})", f"Loaded `{len(rules)}` auto-react rule(s)."

    if sub in ("del", "delete", "rm", "remove") and len(ctx.args) > 2:
        key = " ".join(ctx.args[2:]).strip().lower()
        if key not in rules:
            return [f"Rule not found: {ascii_clean(key)}"], "AUTO-REACT", f"Rule `{ascii_clean(key)}` not found."
        rules.pop(key, None)
        _save_map("autoreact_json", rules)
        return [f"Removed rule: {ascii_clean(key)}"], "AUTO-REACT", f"Deleted auto-react rule `{ascii_clean(key)}`."

    if sub == "add":
        body = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()[3:].strip()
        k, v = _split_kv(body)
        if not k or not v:
            usage = f"Usage: {ctx.prefix}autoreact add <keyword> => <emoji>"
            return [usage], "AUTO-REACT", usage
        rules[k] = v
        _save_map("autoreact_json", rules)
        return [f"Added: '{ascii_clean(k)}' -> react"], "AUTO-REACT", f"Saved auto-react rule for `{ascii_clean(k)}`."

    usage = f"Usage: {ctx.prefix}autoreact <list|add word => emoji|del word>"
    return [usage], "AUTO-REACT", usage


def _on_message(msg, bot, token):
    if not isinstance(msg, dict):
        return
    author = msg.get("author") or {}
    if author.get("bot") or msg.get("webhook_id"):
        return
    content = str(msg.get("content") or "").strip()
    if not content:
        return

    cfg = read_config()
    prefix = str(cfg.get("prefix") or ".")
    if content.startswith(prefix):
        return

    channel_id = str(msg.get("channel_id") or "")
    msg_id = str(msg.get("id") or "")
    author_id = str(author.get("id") or "")
    if not (channel_id and msg_id and token):
        return

    sess_uid = str((safe_session_user(getattr(bot, "gateway", None)) or {}).get("id") or "")
    self_uid = sess_uid or (get_self_id(token) or "")

    # 1. Self message text macro expansion
    if self_uid and author_id == self_uid and str(cfg.get("macros_auto_expand") or "true").lower() != "false":
        macros = _load_map("macros_json")
        if macros:
            lowered = content.lower()
            if lowered in macros and macros[lowered] != content:
                _discord_req("PATCH", token, f"/channels/{channel_id}/messages/{msg_id}", body={"content": macros[lowered]}, bot=bot)

    # 2. Keyword auto-react
    rules = _load_map("autoreact_json")
    if rules:
        lowered = content.lower()
        for kw, emoji_val in rules.items():
            if not (kw and emoji_val):
                continue
            matched = bool(re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", lowered)) if kw[0].isalnum() else (kw in lowered)
            if matched:
                enc = _encode_reaction(emoji_val)
                if enc:
                    _discord_req("PUT", token, f"/channels/{channel_id}/messages/{msg_id}/reactions/{enc}/@me", bot=bot)
                    break


def setup(registry):
    registry.register_command("macro", handle_macro, aliases=["macros", "shortcut"], desc="Create and expand text macro shortcuts automatically.", usage=".macro <list|add key => text|del key|expand on/off>", owner_only=True, category="modular")
    registry.register_command("autoreact", handle_autoreact, aliases=["reactrule", "arule"], desc="Auto-react to keyword messages with specified emojis.", usage=".autoreact <list|add word => emoji|del word>", owner_only=True, category="modular")
    registry.register_hook("on_message", _on_message)
