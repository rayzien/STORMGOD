"""
commands/utility_commands.py — AFK, Snipe, AutoReply, and Donation Text Commands for STORMGOD
"""
import os
import time
import json
from utils import normalize_token, read_config, write_config

# Snipe Cache: channel_id -> list of deleted message dicts [{author_name, author_id, content, time_str, timestamp}]
SNIPE_CACHE = {}

# AutoReply storage file
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUTOREPLY_FILE = os.path.join(BASE_DIR, "autoreply.json")


def load_autoreplies():
    if os.path.exists(AUTOREPLY_FILE):
        try:
            with open(AUTOREPLY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"enabled": True, "triggers": {}}


def save_autoreplies(data):
    try:
        with open(AUTOREPLY_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"[STORMGOD AUTOREPLY] Error saving file: {e}")


def get_merged_triggers(config=None):
    """Returns active keyword triggers; uses config['custom_phrases'] as single source once present."""
    cfg = config if isinstance(config, dict) else read_config()
    if "custom_phrases" in cfg:
        merged = {}
        raw_phrases = cfg.get("custom_phrases") or ""
        try:
            plist = json.loads(raw_phrases) if raw_phrases else []
            if isinstance(plist, list):
                for item in plist:
                    if not isinstance(item, dict):
                        continue
                    k = str(item.get("phrase") or "").strip().lower()
                    v = str(item.get("reply") or "").strip()
                    if k and v:
                        merged[k] = v
        except Exception:
            pass
        return merged

    merged = {}
    for trig, resp in (AUTOREPLY_DATA.get("triggers") or {}).items():
        k = str(trig or "").strip().lower()
        v = str(resp or "").strip()
        if k and v:
            merged[k] = v
    return merged


def _sync_triggers_to_config(triggers_dict):
    clean_list = [{"phrase": k, "reply": v} for k, v in (triggers_dict or {}).items() if k and v]
    write_config({"custom_phrases": json.dumps(clean_list)})

# Global AutoReply Data
AUTOREPLY_DATA = load_autoreplies()

def record_deleted_message(channel_id, author_name, author_id, content):
    if not channel_id or not content:
        return
    if channel_id not in SNIPE_CACHE:
        SNIPE_CACHE[channel_id] = []

    time_str = time.strftime("%H:%M:%S")
    entry = {
        "author_name": author_name or "Unknown User",
        "author_id": str(author_id or ""),
        "content": content,
        "time_str": time_str,
        "timestamp": time.time()
    }

    SNIPE_CACHE[channel_id].insert(0, entry)
    if len(SNIPE_CACHE[channel_id]) > 20:
        SNIPE_CACHE[channel_id].pop()

# --- AFK COMMAND HANDLER ---

def handle_afk(bot, token, channel_id, args, state, update_state_func):
    """
    Text Command: .afk [on <msg> | off | status | msg <msg> | <msg>]
    Controls AFK auto-responder state and custom away message via chat.
    Works even when Discord presence is Online (replies in DMs and @mentions/replies).
    """
    prefix = state.get("prefix", ".")
    config = read_config()
    norm_tok = normalize_token(token or "")
    token1 = normalize_token(config.get("token", ""))
    token2 = normalize_token(config.get("token2", ""))
    afk_key = "afk_msg2" if (norm_tok and norm_tok == token2 and norm_tok != token1) else "afk_msg1"

    current_afk_enabled = str(config.get("afk_enabled", "false")).strip().lower() == "true"
    current_msg = (config.get(afk_key) or config.get("afk_msg") or "").strip() or "I am currently AFK / away from keyboard."

    if len(args) < 2 or args[1].lower() in ("status", "info", "check"):
        lines = [
            "AFK AUTO-RESPONDER MODULE",
            "------------------------------------------",
            f"Status: {'ENABLED (ACTIVE)' if current_afk_enabled else 'DISABLED'}",
            f"Message: \"{current_msg[:38]}\"",
            "Scope: DMs + Server @mentions/replies (even Online)",
            "------------------------------------------",
            f"Turn ON:  {prefix}afk on [message]",
            f"Quick ON: {prefix}afk <message>",
            f"Turn OFF: {prefix}afk off",
        ]
        text_msg = (
            f"[AFK AUTO-RESPONDER STATUS]\n"
            f"- Status: {'ENABLED' if current_afk_enabled else 'DISABLED'}\n"
            f"- Away Message: \"{current_msg}\""
        )
        return lines, "AFK STATUS", text_msg

    subcmd = args[1].lower()

    if subcmd in ["off", "disable", "stop"]:
        update_state_func(token, {"afk_enabled": "false"})
        lines = [
            "AFK MODE DEACTIVATED",
            "------------------------------------------",
            "Status: DISABLED",
            "Auto-responder halted.",
        ]
        return lines, "AFK DEACTIVATED", "[OFF] AFK Mode Deactivated."

    elif subcmd in ["msg", "message", "setmsg"]:
        if len(args) < 3:
            return handle_afk(bot, token, channel_id, [], state, update_state_func)
        new_msg = " ".join(args[2:]).strip()
        update_state_func(token, {afk_key: new_msg, "afk_msg": new_msg})
        lines = [
            "AFK MESSAGE UPDATED",
            "------------------------------------------",
            f"Away Msg: \"{new_msg[:38]}\"",
            f"AFK Enabled: {current_afk_enabled}",
        ]
        return lines, "AFK MSG SAVED", f"[+] AFK Message Updated: \"{new_msg}\""

    else:
        # Both `.afk on [msg]` and direct `.afk <msg>` enable AFK mode cleanly
        if subcmd in ("on", "enable", "start"):
            custom_msg = " ".join(args[2:]).strip() if len(args) > 2 else current_msg
        else:
            custom_msg = " ".join(args[1:]).strip() or current_msg
        update_state_func(token, {"afk_enabled": "true", afk_key: custom_msg, "afk_msg": custom_msg})
        try:
            import utility_controller
            utility_controller.AFK_COOLDOWNS.clear()
        except Exception:
            pass
        lines = [
            "AFK MODE ACTIVATED",
            "------------------------------------------",
            "Status: ENABLED (ACTIVE EVEN ONLINE)",
            f"Away Msg: \"{custom_msg[:38]}\"",
            "Replies inline to DMs + @mentions/replies.",
            "------------------------------------------",
            f"Turn off: {prefix}afk off",
        ]
        return lines, "AFK ACTIVATED", f"[AFK] AFK Mode Activated: \"{custom_msg}\""

# --- SNIPE COMMAND HANDLER ---

def handle_snipe(bot, token, channel_id, args, state, update_state_func=None):
    """
    Text Command: .snipe [index | on | off]
    Retrieves recently deleted messages in the current channel or toggles engine state.
    """
    prefix = state.get("prefix", ".")
    deleted_list = SNIPE_CACHE.get(channel_id, [])

    if len(args) > 1:
        sub = args[1].lower()
        if sub in ["on", "enable"] and update_state_func:
            update_state_func(token, {"snipe_enabled": "true"})
            lines = ["SNIPE ENGINE ACTIVATED", "------------------------------------------", "Status: ENABLED"]
            return lines, "SNIPE ACTIVATED", "[ON] Snipe Module Enabled."
        elif sub in ["off", "disable"] and update_state_func:
            update_state_func(token, {"snipe_enabled": "false"})
            lines = ["SNIPE ENGINE DEACTIVATED", "------------------------------------------", "Status: DISABLED"]
            return lines, "SNIPE DEACTIVATED", "[OFF] Snipe Module Disabled."

    if not deleted_list:
        lines = [
            "MESSAGE SNIPER ENGINE",
            "------------------------------------------",
            "Status: NO DELETED MESSAGES CACHED",
            "Waiting for deleted message events.",
        ]
        return lines, "NO SNIPED MESSAGES", "[SNIPE] No recently deleted messages found in this channel."

    idx = 0
    if len(args) > 1 and args[1].isdigit():
        idx = max(0, int(args[1]) - 1)

    if idx >= len(deleted_list):
        idx = len(deleted_list) - 1

    entry = deleted_list[idx]

    lines = [
        f"SNIPED MESSAGE #{idx + 1}",
        "------------------------------------------",
        f"Author:  {entry['author_name'][:25]} ({entry['author_id']})",
        f"Time:    {entry['time_str']}",
        f"Content: {entry['content'][:42]}",
        "------------------------------------------",
        f"Total Cached: {len(deleted_list)} | Next: {prefix}snipe {idx + 2}",
    ]
    return lines, f"SNIPED: {entry['author_name'].upper()}", ""


# --- AUTOREPLY / TRIGGER COMMAND HANDLER ---

def handle_autoreply(bot, token, channel_id, args, state, update_state_func):
    """
    Text Command: .autoreply / .trigger [add <trigger> = <response> | remove <trigger> | list | on | off]
    Manages keyword auto-replies (synced to Supabase storm_config custom_phrases & local JSON).
    """
    prefix = state.get("prefix", ".")
    global AUTOREPLY_DATA
    cfg = read_config()
    triggers = get_merged_triggers(cfg)
    ar_cfg_raw = cfg.get("autoreply_enabled")
    is_on = (str(ar_cfg_raw).strip().lower() != "false") if ar_cfg_raw is not None else AUTOREPLY_DATA.get("enabled", True)

    if len(args) < 2:
        lines = [
            "KEYWORD TRIGGER & AUTO-REPLY ENGINE",
            "------------------------------------------",
            f"Status: {'ENABLED' if is_on else 'DISABLED'}",
            f"Active Triggers: {len(triggers)}",
            "------------------------------------------",
            f"Add:    {prefix}trigger add <kw> = <resp>",
            f"List:   {prefix}trigger list",
            f"Remove: {prefix}trigger remove <kw>",
            f"Toggle: {prefix}trigger on | off",
        ]
        return lines, "AUTOREPLY MANAGER", ""

    subcmd = args[1].lower()

    if subcmd == "add":
        full_text = " ".join(args[2:]).strip()
        sep_hit = None
        best_pos = -1
        for sep in ("=>", "->", "=", "|"):
            pos = full_text.find(sep)
            if pos != -1 and (best_pos == -1 or pos < best_pos):
                best_pos = pos
                sep_hit = sep
        if not sep_hit:
            lines = ["INVALID SYNTAX", "------------------------------------------", f"Syntax: {prefix}trigger add <kw> = <response> (or -> / => / |)"]
            return lines, "SYNTAX ERROR", ""

        trigger, response = [part.strip() for part in full_text.split(sep_hit, 1)]
        if not trigger or not response:
            lines = ["INVALID ENTRY", "------------------------------------------", "Trigger and response cannot be empty."]
            return lines, "ENTRY ERROR", ""

        triggers[trigger.lower()] = response
        AUTOREPLY_DATA["triggers"] = triggers
        save_autoreplies(AUTOREPLY_DATA)
        _sync_triggers_to_config(triggers)

        lines = [
            "TRIGGER ADDED (SYNCED)",
            "------------------------------------------",
            f"Trigger:  \"{trigger[:32]}\"",
            f"Response: \"{response[:32]}\"",
            "Replies inline ONLY to triggering user.",
        ]
        return lines, "TRIGGER ADDED", ""

    elif subcmd in ["remove", "del", "delete"]:
        if len(args) < 3:
            lines = ["MISSING TRIGGER", "------------------------------------------", f"Syntax: {prefix}trigger remove <trigger>"]
            return lines, "MISSING PARAM", ""

        target = " ".join(args[2:]).strip().lower()
        if target in triggers:
            del triggers[target]
            AUTOREPLY_DATA["triggers"] = triggers
            save_autoreplies(AUTOREPLY_DATA)
            _sync_triggers_to_config(triggers)
            lines = ["TRIGGER REMOVED", "------------------------------------------", f"Removed: '{target}'"]
            return lines, "TRIGGER REMOVED", ""
        else:
            lines = ["TRIGGER NOT FOUND", "------------------------------------------", f"No trigger matches: '{target}'"]
            return lines, "NOT FOUND", ""

    elif subcmd in ["list", "show", "all"]:
        if not triggers:
            lines = ["NO ACTIVE TRIGGERS", "------------------------------------------", f"Add trigger: {prefix}trigger add <kw> = <resp>"]
            return lines, "NO TRIGGERS", ""

        lines = [f"REGISTERED TRIGGERS ({len(triggers)})", "------------------------------------------"]
        for idx, (trig, resp) in enumerate(list(triggers.items())[:12], start=1):
            lines.append(f"{idx}. '{trig[:18]}' -> '{resp[:26]}'")
        return lines, "AUTOREPLY LIST", ""

    elif subcmd in ["on", "enable"]:
        AUTOREPLY_DATA["enabled"] = True
        save_autoreplies(AUTOREPLY_DATA)
        update_state_func(token, {"autoreply_enabled": "true"})
        return ["AUTOREPLY ENGINE ON", "------------------------------------------", "Status: ENABLED"], "AUTOREPLY ON", ""

    elif subcmd in ["off", "disable"]:
        AUTOREPLY_DATA["enabled"] = False
        save_autoreplies(AUTOREPLY_DATA)
        update_state_func(token, {"autoreply_enabled": "false"})
        return ["AUTOREPLY ENGINE OFF", "------------------------------------------", "Status: DISABLED"], "AUTOREPLY OFF", ""

    return handle_autoreply(bot, token, channel_id, [], state, update_state_func)


# --- DONATE COMMAND HANDLER ---

def handle_donate(prefix):
    """
    Text Command: .donate
    Displays developer support and donation channels.
    """
    lines = [
        "STORMGOD DEVELOPER DONATIONS",
        "------------------------------------------",
        "Developed by: rayzien",
        "Support tier: Open Source & Free",
        "------------------------------------------",
        "Direct Support: Contact rayzien",
        "Dashboard: /pages/premium.html",
    ]
    return lines, "SUPPORT & DONATIONS", ""
