import os
import time
from dotenv import load_dotenv
from utils import get_self_id, is_authorized, normalize_token, read_config, safe_session_user, send_text_to_discord, write_config

load_dotenv()

PROJECT_NAME = os.getenv("PROJECT_NAME", "STORM GOD")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def get_node_state(token=None):
    config = read_config()
    token_idx = 1
    if token and token == config.get("token2"):
        token_idx = 2
        
    chan_key = "target_channel" if token_idx == 1 else f"target_channel{token_idx}"
    
    return {
        "prefix": config.get("prefix", "."),
        "farm_enabled": config.get("farm_enabled", "true") == "true",
        "target_channel": config.get(chan_key, ""),
        "listener_id": config.get("listener_id", "self"),
        "music_enabled": config.get("music_enabled", "true") == "true",
        "music_quality": config.get("music_quality", "high"),
        "video_enabled": config.get("video_enabled", "true") == "true",
        "video_quality": config.get("video_quality", "1080p"),
        "snipe_enabled": config.get("snipe_enabled", "true") == "true",
        "autoreply_enabled": config.get("autoreply_enabled", "true") == "true",
        "vcmusic_enabled": config.get("vcmusic_enabled", "true") == "true",
        "afk_enabled": config.get("afk_enabled", "false") == "true",
        "token": config.get("token", ""),
    }

def _parse_bool_str(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return "true" if str(v).strip().lower() in ("true", "1", "yes", "on", "enabled") else "false"


def update_node_state(token, data):
    key_map = {
        "farm_enabled": _parse_bool_str,
        "music_enabled": _parse_bool_str,
        "video_enabled": _parse_bool_str,
        "snipe_enabled": _parse_bool_str,
        "autoreply_enabled": _parse_bool_str,
        "vcmusic_enabled": _parse_bool_str,
        "afk_enabled": _parse_bool_str,
        "access_mode": lambda v: "public" if str(v).strip().lower() == "public" else "private",
        "prefix": str,
        "target_channel": str,
        "listener_id": str,
    }
    updates = {}
    for k, v in data.items():
        updates[k] = key_map[k](v) if k in key_map else str(v)
    write_config(updates)


import json as _json
import commands
from cog_manager import get_cog_manager
from commands.utility_commands import record_deleted_message, AUTOREPLY_DATA, get_merged_triggers

RECENT_MESSAGES_CACHE = {}  # message_id -> {author_name, author_id, channel_id, content, message_id}
CHANNEL_RECENT_MESSAGES = {}  # channel_id -> list[dict]
AFK_COOLDOWNS = {}
TRIGGER_COOLDOWNS = {}


def get_recent_channel_message(channel_id, exclude_msg_id=None, prefix="."):
    """Returns the most recent non-command cached message in a channel for fallback .save."""
    items = CHANNEL_RECENT_MESSAGES.get(str(channel_id or "")) or []
    for item in reversed(items):
        if exclude_msg_id and str(item.get("id")) == str(exclude_msg_id):
            continue
        if prefix and str(item.get("content") or "").startswith(prefix):
            continue
        return item
    return None

def _extract_gateway_msg(resp):
    """Safely extracts Discord event dict even when discum's Types.msgTypes lacks newer message types."""
    try:
        parsed = resp.parsed.auto()
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    raw = getattr(resp, "raw", None)
    if isinstance(raw, dict):
        d = raw.get("d")
        if isinstance(d, dict):
            return dict(d)
    return {}

def on_message_delete(resp, bot, token):
    if resp.event.message_deleted:
        try:
            msg_data = _extract_gateway_msg(resp)
            msg_id = msg_data.get("id")
            channel_id = msg_data.get("channel_id")

            cached = RECENT_MESSAGES_CACHE.get(msg_id)
            if cached:
                record_deleted_message(
                    channel_id=cached["channel_id"],
                    author_name=cached["author_name"],
                    author_id=cached["author_id"],
                    content=cached["content"]
                )
            elif msg_data.get("content"):
                record_deleted_message(
                    channel_id=channel_id,
                    author_name=msg_data.get("author", {}).get("username", "Unknown User"),
                    author_id=msg_data.get("author", {}).get("id", ""),
                    content=msg_data.get("content")
                )
            get_cog_manager().emit_hook("on_message_delete", msg_data, bot, token)
        except Exception:
            pass

def _resolve_afk_message(config, token):
    token = normalize_token(token or "")
    token1 = normalize_token(config.get("token", ""))
    token2 = normalize_token(config.get("token2", ""))
    msg_val = ""
    if token and token == token1:
        msg_val = config.get("afk_msg1") or config.get("afk_msg") or ""
    elif token and token == token2:
        msg_val = config.get("afk_msg2") or config.get("afk_msg") or ""
    else:
        msg_val = config.get("afk_msg") or config.get("afk_msg1") or ""
    return str(msg_val or "").strip() or "I am currently AFK / away from keyboard."


def _is_targeted_for_afk(msg, guild_id, bot_id, content):
    if not guild_id:
        return True  # Always reply to DMs when AFK is enabled (even when Online)
    if not bot_id:
        return False
    for m in (msg.get("mentions") or []):
        if isinstance(m, dict) and str(m.get("id") or "") == bot_id:
            return True
    if f"<@{bot_id}>" in content or f"<@!{bot_id}>" in content:
        return True
    ref_msg = msg.get("referenced_message")
    if isinstance(ref_msg, dict):
        ref_author = ref_msg.get("author") or {}
        if str(ref_author.get("id") or "") == bot_id:
            return True
    return False


def on_message(resp, bot, token):
    if resp.event.message:
        msg = _extract_gateway_msg(resp)
        if not msg:
            return
        token = normalize_token(token or "")
        author = msg.get("author") or {}
        author_id = str(author.get("id") or "")
        author_name = author.get("global_name") or author.get("username") or "Unknown"
        is_bot = bool(author.get("bot")) or bool(msg.get("webhook_id"))
        channel_id = str(msg.get("channel_id") or "")
        guild_id = str(msg.get("guild_id") or "") or None
        raw_content = str(msg.get("content") or "")
        content = raw_content.strip()
        msg_id = str(msg.get("id") or "") or None
        bot_user = safe_session_user(getattr(bot, "gateway", None))
        bot_id = str(bot_user.get("id") or "") or (get_self_id(token) if token else "")

        if msg_id and (content or msg.get("attachments") or msg.get("embeds")):
            RECENT_MESSAGES_CACHE[msg_id] = {
                "id": msg_id,
                "author_name": author_name,
                "author_id": author_id,
                "channel_id": channel_id,
                "guild_id": guild_id or "",
                "content": content,
                "author": author,
                "attachments": msg.get("attachments") or [],
                "embeds": msg.get("embeds") or [],
                "timestamp": msg.get("timestamp") or "",
            }
            if len(RECENT_MESSAGES_CACHE) > 500:
                RECENT_MESSAGES_CACHE.pop(next(iter(RECENT_MESSAGES_CACHE)))
            if channel_id:
                clist = CHANNEL_RECENT_MESSAGES.setdefault(channel_id, [])
                clist.append(RECENT_MESSAGES_CACHE[msg_id])
                if len(clist) > 25:
                    del clist[:-25]

        config = read_config()
        state = get_node_state(token)
        prefix = state.get("prefix", ".") or "."
        is_command = bool(content.startswith(prefix))

        if not is_command:
            # Notify plug-and-play cog hooks on regular messages
            get_cog_manager().emit_hook("on_message", msg, bot, token)

            # Never auto-reply to bots, webhooks, or our own messages (require resolved bot_id)
            if not is_bot and author_id and bot_id and author_id != bot_id:
                now = time.time()
                # 1. AFK Auto-Responder (active even while Discord presence is Online; replies inline ONLY to sender)
                if str(config.get("afk_enabled", "false")).strip().lower() == "true" and _is_targeted_for_afk(msg, guild_id, bot_id, content):
                    try:
                        afk_key = (channel_id, author_id)
                        last_afk = AFK_COOLDOWNS.get(afk_key, 0.0)
                        if now - last_afk >= 45.0:
                            afk_msg = _resolve_afk_message(config, token)
                            reply_payload = f"[AFK] {afk_msg}"
                            ok = send_text_to_discord(
                                token,
                                channel_id,
                                reply_payload,
                                bot=bot,
                                reply_to_message_id=msg_id,
                                guild_id=guild_id,
                                mention_replied_user=True,
                            )
                            if ok:
                                AFK_COOLDOWNS[afk_key] = now
                                try:
                                    from web_server import add_log, record_sent_reply
                                    scope_lbl = "DM" if not guild_id else "mention/reply"
                                    record_sent_reply("AFK", author_name, author_id, channel_id, guild_id or "", scope_lbl, content, reply_payload, status="SENT")
                                    add_log(f"AFK replied to {author_name} ({scope_lbl})", record_feed=False)
                                except Exception:
                                    pass
                    except Exception:
                        pass

                # 2. Trigger / Custom Phrase Auto-Responder (replies inline ONLY to the triggering user)
                ar_cfg_raw = config.get("autoreply_enabled")
                ar_cfg_on = (str(ar_cfg_raw).strip().lower() != "false") if ar_cfg_raw is not None else AUTOREPLY_DATA.get("enabled", True)
                if ar_cfg_on and content:
                    try:
                        content_lower = content.lower()
                        triggers = get_merged_triggers(config)
                        for trig, reply_text in triggers.items():
                            if not trig or not reply_text:
                                continue
                            if trig in content_lower:
                                t_key = (channel_id, author_id, trig)
                                if now - TRIGGER_COOLDOWNS.get(t_key, 0.0) < 5.0:
                                    break
                                ok = send_text_to_discord(
                                    token,
                                    channel_id,
                                    reply_text,
                                    bot=bot,
                                    reply_to_message_id=msg_id,
                                    guild_id=guild_id,
                                    mention_replied_user=True,
                                )
                                if ok:
                                    TRIGGER_COOLDOWNS[t_key] = now
                                    try:
                                        from web_server import add_log, record_sent_reply
                                        record_sent_reply("TRIGGER", author_name, author_id, channel_id, guild_id or "", trig, content, reply_text, status="SENT")
                                        add_log(f"Trigger '{trig}' replied to {author_name}", record_feed=False)
                                    except Exception:
                                        pass
                                break
                    except Exception:
                        pass
            return

        if not is_authorized(author_id, token, self_id=bot_id, is_bot=is_bot):
            return

        from web_server import add_log, record_command_event
        add_log(f"CMD: '{content}' by {author_name}")
        record_command_event(content, author_name, "PROCESSING")

        try:
            commands.execute(
                content=content,
                prefix=prefix,
                state=state,
                token=token,
                channel_id=channel_id,
                author_id=author_id,
                author_name=author_name,
                bot=bot,
                update_state_func=update_node_state,
                guild_id=guild_id,
                raw_msg=msg
            )
            record_command_event(content, author_name, "DONE")
        except Exception as cmd_err:
            record_command_event(content, author_name, "ERROR")
            add_log(f"CMD ERROR '{content}': {cmd_err}")

def setup(bot, token=None):
    try:
        get_cog_manager().bootstrap()
    except Exception as e:
        print(f"[{PROJECT_NAME}] Cog bootstrap notice: {e}")
    bot.gateway.command({"function": lambda resp: on_message(resp, bot, token), "name": "MESSAGE_CREATE"})
    bot.gateway.command({"function": lambda resp: on_message_delete(resp, bot, token), "name": "MESSAGE_DELETE"})

