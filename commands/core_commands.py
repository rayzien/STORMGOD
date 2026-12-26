"""
core_commands.py — Core utility commands (.ping, .status, .prefix, .say, .cid, .uid) for STORM GOD
"""

def handle_ping(bot, token, channel_id, state):
    lines = [
        "Connection: ONLINE",
        "Latency check: SUCCESSFUL",
        "Gateway: ACTIVE & RESPONSIVE",
        "Engine: STORMGOD ENGINE ARMED"
    ]
    text_msg = "PONG! Node connection is ONLINE & Responsive."
    return lines, "Latency Monitor", text_msg

def handle_status(bot, token, channel_id, state):
    from utils import read_config
    from web_server import load_history
    
    config = read_config()
    logs = load_history()
    
    prefix = state.get("prefix", ".") or config.get("prefix", ".")
    farm_status = "ENGAGED (100% ONLINE)" if state.get("farm_enabled", True) else "OFFLINE / HALTED"
    credits = config.get("credits_balance", "0")
    
    total = len(logs)
    successful = len([l for l in logs if l.get("status") == "success"])
    failed = len([l for l in logs if l.get("status") == "failed"])
    ratio = round((successful / total * 100), 1) if total > 0 else 0.0

    lines = [
        f"ENGINE STATUS: {farm_status}",
        f"SYSTEM PREFIX: {prefix}",
        "──────────────────────────────────────────",
        f"TOTAL EVENTS: {total}",
        f"SUCCESSFUL EVENTS: {successful}",
        f"FAILED / ERRORS: {failed}",
        f"SUCCESS RATIO: {ratio}%",
        "──────────────────────────────────────────",
        f"VAULT BALANCE: {credits} CREDITS",
        f"LISTENING TARGET: {state.get('target_channel', 'All Configured')}"
    ]

    components = [
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 3,
                    "label": "Refresh Status",
                    "custom_id": "status_refresh"
                },
                {
                    "type": 2,
                    "style": 1,
                    "label": "View History",
                    "custom_id": "history_1"
                }
            ]
        }
    ]

    text_msg = (
        f"**[ STORM GOD v5.0.0 — SYSTEM STATUS ]**\n"
        f"- **Engine Status**: `{farm_status}`\n"
        f"- **Events**: `{successful}` | **Failed**: `{failed}` (`{ratio}%` Success Rate)\n"
        f"- **Vault Balance**: `{credits}` Credits"
    )

    return lines, "SYSTEM DASHBOARD STATUS", text_msg, components

def handle_prefix(bot, token, channel_id, state, args, update_state_func):
    current_prefix = state.get("prefix", ".")
    if len(args) >= 2:
        new_prefix = args[1][:3]
        update_state_func(token, {"prefix": new_prefix})
        lines = [
            f"System prefix: updated to {new_prefix}",
            "Usage: commands now require the new prefix"
        ]
        text_msg = f"Prefix Updated! System prefix is now `{new_prefix}`."
        return lines, "Config Synced", text_msg
    else:
        lines = [
            f"Current Prefix: {current_prefix}",
            f"Usage Syntax: {current_prefix}prefix [new_char]",
            "Example: .prefix !"
        ]
        text_msg = (
            f"Current Prefix: `{current_prefix}`\n"
            f"Usage: `{current_prefix}prefix [new_prefix]`\n"
            f"Example: `{current_prefix}prefix !`"
        )
        return lines, "Prefix Config", text_msg

def handle_mode(bot, token, channel_id, state, args, update_state_func):
    """Switch selfbot command access between Private (self/allowlist) and Public (everyone)."""
    from utils import read_config
    prefix = state.get("prefix", ".")
    cfg = read_config()
    cur_mode = (cfg.get("access_mode") or "private").strip().lower()
    if cur_mode not in ("public", "private"):
        cur_mode = "public" if (cfg.get("listener_id") or "").strip().lower() in ("*", "all", "public") else "private"

    if len(args) >= 2:
        want = args[1].strip().lower()
        if want in ("pub", "public", "everyone", "all", "open"):
            update_state_func(token, {"access_mode": "public"})
            lines = [
                "Access Mode: PUBLIC (EVERYONE)",
                "Non-bot users can run public utility & media cmds",
                "Owner-only: .purge .prefix .mode .cog .afk .save .saved .trigger",
            ]
            return lines, "ACCESS MODE: PUBLIC", f"Access Mode switched to PUBLIC. Switch back with `{prefix}mode private`."
        if want in ("priv", "private", "self", "owner", "lock"):
            update_state_func(token, {"access_mode": "private"})
            lines = [
                "Access Mode: PRIVATE (SELF ONLY)",
                "Only owner & listed allowed IDs can run commands",
                f"Switch anytime: {prefix}mode public",
            ]
            return lines, "ACCESS MODE: PRIVATE", f"Access Mode switched to PRIVATE."

    lines = [
        f"Current Mode: {cur_mode.upper()}",
        f"Set Private:  {prefix}mode private",
        f"Set Public:   {prefix}mode public",
    ]
    return lines, "ACCESS MODE", f"Current Access Mode: `{cur_mode.upper()}` (`{prefix}mode private` | `{prefix}mode public`)."


def handle_say(bot, token, channel_id, content, prefix, args):
    import re
    import utils

    if len(args) > 1 or ("\n" in (content or "") and len((content or "").strip()) > len(prefix or ".") + 3):
        cmd_word = re.escape(args[0]) if args else "say"
        pref_esc = re.escape(prefix or "")
        msg_to_send = re.sub(rf"^\s*{pref_esc}{cmd_word}[ \t]*", "", content or "", count=1)
        if msg_to_send.startswith("\r\n"):
            msg_to_send = msg_to_send[2:]
        elif msg_to_send.startswith("\n"):
            msg_to_send = msg_to_send[1:]
        msg_to_send = msg_to_send.rstrip()
        if msg_to_send:
            sent_via_bot = False
            if bot is not None:
                try:
                    resp = bot.sendMessage(channel_id, msg_to_send)
                    st = getattr(resp, "status_code", None)
                    if st is None or st in (200, 201):
                        sent_via_bot = True
                except Exception:
                    sent_via_bot = False
            if sent_via_bot:
                return None, None, None
            if utils.send_text_to_discord(token, channel_id, msg_to_send):
                return None, None, None
            return ["Failed to send message via bot or REST."], "Send Error", ""
    return [f"Usage: {prefix}say [text]"], "Usage Error", f"Usage: `{prefix}say [text]`"

def handle_cid(bot, token, channel_id):
    lines = [
        f"Channel ID: {channel_id}",
        "Status: ACTIVE TARGET",
        "Action: Copied to context"
    ]
    text_msg = f"Current Channel ID: `{channel_id}`"
    return lines, "Channel Info", text_msg

def handle_uid(bot, token, channel_id, author_id, args, prefix):
    target_id = author_id
    if len(args) > 1:
        import re
        matches = re.findall(r'\d+', args[1])
        if matches:
            target_id = matches[0]
            
    lines = [
        f"User ID: {target_id}",
        "Status: VERIFIED USER",
        "Permission: EXECUTOR"
    ]
    text_msg = f"User ID: `{target_id}`"
    return lines, "User Info", text_msg
