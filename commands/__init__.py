"""
commands/__init__.py — Central Command Router & Dispatcher for STORM GOD
"""
from utils import is_owner_authorized, safe_session_user, send_image_to_discord, send_text_to_discord
from .ascii_ui import send_ascii_animated, strip_emojis

from .help_command import get_help_manifest, handle_unknown_command
from .core_commands import (
    handle_ping, handle_status, handle_prefix, handle_mode, handle_say, handle_cid, handle_uid
)
from .awake_command import handle_awake
from .search_command import handle_search
from .catcher_commands import handle_dark, handle_cooldown, handle_stop
from .prompt_commands import handle_prompt_action
from .premium_commands import handle_premium
from .purge_commands import handle_purge
from .history_command import handle_history
from .channel_commands import handle_allow, handle_block
from .music_command import (
    handle_music_download, handle_music_search, handle_music_select,
    handle_music_play, handle_music_quality, handle_music_info,
    handle_music_queue, handle_music_stop, handle_music_skip,
    handle_vcmusic, handle_vcvideo
)
from .video_command import (
    handle_video_download, handle_video_search, handle_video_select,
    handle_video_quality
)
from cog_manager import CogContext, get_cog_manager, handle_cog_command
from .utility_commands import handle_afk, handle_snipe, handle_autoreply, handle_donate
from .voice_engine import handle_vc_join, handle_vc_leave, handle_voice_message
from .sticker_commands import handle_add_sticker, handle_sticker_collection, handle_send_sticker
from .emoji_commands import handle_emoji_send, handle_emoji_list, handle_emoji_search

# Commands that modify system settings, read/mutate private vault/triggers, or execute admin actions remain owner-only in Public mode
_OWNER_ONLY_CMDS = {
    "purge", "purgeall", "prefix", "allow", "block", "mode", "public", "private",
    "cog", "cogs", "plugin", "plugins", "say", "afk", "away",
    "save", "saved", "saves", "savedlist",
    "autoreply", "ar", "autoresponder", "trigger", "triggers",
    "dark", "stop", "cooldown", "mq", "mquality", "quality", "vq", "vquality", "add",
    "awake", "keepalive", "keepawake",
}


def dispatch_command(cmd, args, content, prefix, state, token, channel_id, author_id, author_name, bot, update_state_func, guild_id=None, raw_msg=None):
    cmd = cmd.lower()
    sub0 = args[1].lower() if len(args) > 1 else ""
    is_owner_only = (cmd in _OWNER_ONLY_CMDS) or (cmd in ("snipe", "snip") and sub0 in ("on", "off", "enable", "disable"))

    if is_owner_only:
        bot_uid = str((safe_session_user(getattr(bot, "gateway", None)) or {}).get("id") or "")
        if not is_owner_authorized(author_id, token, self_id=bot_uid or None):
            lines = [
                f"Command '{prefix}{cmd}' is owner-only in PUBLIC mode.",
                "Ask the account owner or switch back to PRIVATE.",
            ]
            return lines, "OWNER ONLY COMMAND", f"Command `{prefix}{cmd}` is restricted to the account owner."

    # ── PLUG-AND-PLAY COG MANAGER ──
    if cmd in ["cog", "cogs", "plugin", "plugins"]:
        return handle_cog_command(bot, token, channel_id, args, state, author_id)

    # ── HELP ──
    if cmd == "help":
        query = args[1] if len(args) > 1 else None
        return get_help_manifest(prefix, query)

    # ── CORE ──
    elif cmd == "ping":
        return handle_ping(bot, token, channel_id, state)

    elif cmd == "status":
        return handle_status(bot, token, channel_id, state)

    elif cmd in ["history", "hist", "logs", "loots"]:
        return handle_history(bot, token, channel_id, args, state)

    elif cmd == "allow":
        return handle_allow(bot, token, channel_id, args, state, update_state_func)

    elif cmd == "block":
        return handle_block(bot, token, channel_id, args, state, update_state_func)

    elif cmd == "prefix":
        return handle_prefix(bot, token, channel_id, state, args, update_state_func)

    elif cmd == "mode":
        return handle_mode(bot, token, channel_id, state, args, update_state_func)

    elif cmd in ("public", "private"):
        return handle_mode(bot, token, channel_id, state, [cmd, cmd], update_state_func)

    elif cmd == "say":
        return handle_say(bot, token, channel_id, content, prefix, args)

    elif cmd == "cid":
        return handle_cid(bot, token, channel_id)

    elif cmd == "uid":
        return handle_uid(bot, token, channel_id, author_id, args, prefix)

    # ── AUTOMATION ──
    elif cmd == "dark":
        return handle_dark(bot, token, channel_id, state, update_state_func)

    elif cmd == "cooldown":
        return handle_cooldown(bot, token, channel_id, prefix)

    elif cmd == "stop":
        return handle_stop(bot, token, channel_id, update_state_func, prefix)

    elif cmd in ["purge", "purgeall"]:
        return handle_purge(bot, token, channel_id, author_id, args, state)

    elif cmd in ["yes", "accept"]:
        return handle_prompt_action("yes", bot, channel_id, prefix)

    elif cmd in ["no", "disagree"]:
        return handle_prompt_action("no", bot, channel_id, prefix)

    elif cmd == "premium":
        return handle_premium(prefix)

    # ── AFK ──
    elif cmd in ["afk", "away"]:
        return handle_afk(bot, token, channel_id, args, state, update_state_func)

    # ── SNIPE ──
    elif cmd in ["snipe", "snip"]:
        if len(args) > 1 and args[1].lower() in ["on", "enable"]:
            return handle_snipe(bot, token, channel_id, args, state, update_state_func)
        if not state.get("snipe_enabled", True):
            lines = ["SNIPE MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF", f"Enable: {prefix}snipe on"]
            return lines, "SNIPE DISABLED", f"Snipe module is currently disabled. Type `{prefix}snipe on` or toggle ON in dashboard settings."
        return handle_snipe(bot, token, channel_id, args, state, update_state_func)

    # ── AUTOREPLY ──
    elif cmd in ["autoreply", "ar", "autoresponder", "trigger", "triggers"]:
        return handle_autoreply(bot, token, channel_id, args, state, update_state_func)

    # ── VOICE MESSAGES & VC CONTROLS ──
    elif cmd in ["vmsg", "voicemsg", "vm", "sendvoice"]:
        return handle_voice_message(bot, token, channel_id, args, state, author_id, raw_msg=raw_msg)

    elif cmd in ["vcjoin", "vcconnect", "joinvc"]:
        return handle_vc_join(bot, token, channel_id, args, state, author_id, guild_id=guild_id)

    elif cmd in ["vcleave", "vcdisc", "vcdc", "leavevc"]:
        return handle_vc_leave(bot, token, channel_id, args, state, guild_id=guild_id)

    # ── DONATE & AWAKE & SEARCH ──
    elif cmd in ["donate", "donations", "tip", "support"]:
        return handle_donate(prefix)

    elif cmd in ["awake", "keepalive", "keepawake"]:
        return handle_awake(args, state)

    elif cmd in ["search", "google", "find", "web"]:
        return handle_search(bot, token, channel_id, args, state)

    # ── STICKER MANAGER ──
    elif cmd == "add" and len(args) > 1 and args[1].lower() == "sticker":
        return handle_add_sticker(bot, token, channel_id, args, guild_id)

    elif cmd == "c":
        return handle_sticker_collection(bot, token, channel_id, args)

    elif cmd == "sticker":
        return handle_send_sticker(bot, token, channel_id, args)

    # ── EMOJI MANAGER ──
    elif cmd == "e":
        return handle_emoji_send(bot, token, channel_id, args, guild_id)

    elif cmd == "efind":
        from .emoji_commands import handle_emoji_find
        return handle_emoji_find(bot, token, channel_id, args, guild_id)

    elif cmd in ["elist", "emojis"]:
        return handle_emoji_list(bot, token, channel_id, args)

    elif cmd == "esearch":
        return handle_emoji_search(bot, token, channel_id, args)

    # ── MUSIC & VC ──
    elif cmd in ["mdl", "mdownload"]:
        if not state.get("music_enabled", True):
            lines = ["MUSIC MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "MUSIC DISABLED", "Music module is currently disabled in settings."
        return handle_music_download(bot, token, channel_id, args, state, author_id)

    elif cmd in ["msearch", "searchmusic"]:
        if not state.get("music_enabled", True):
            lines = ["MUSIC MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "MUSIC DISABLED", "Music module is currently disabled in settings."
        return handle_music_search(bot, token, channel_id, args, state, author_id)

    elif cmd in ["ms", "mselect", "mn"]:
        if not state.get("music_enabled", True):
            lines = ["MUSIC MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "MUSIC DISABLED", "Music module is currently disabled in settings."
        return handle_music_select(bot, token, channel_id, args, state, author_id)

    elif cmd in ["mplay", "play", "music"]:
        if not state.get("music_enabled", True):
            lines = ["MUSIC MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "MUSIC DISABLED", "Music player module is currently disabled in settings."
        return handle_music_play(bot, token, channel_id, args, state, author_id, guild_id=guild_id)

    elif cmd in ["vcmusic", "vcaudio", "vcplay"]:
        if not state.get("vcmusic_enabled", True):
            lines = ["VC MUSIC MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "VC MUSIC DISABLED", "Voice channel music module is currently disabled in settings."
        return handle_vcmusic(bot, token, channel_id, args, state, author_id=author_id, guild_id=guild_id)

    elif cmd in ["vcvideo", "vcstream"]:
        if not state.get("vcmusic_enabled", True):
            lines = ["VC VIDEO MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "VC VIDEO DISABLED", "Voice channel video module is currently disabled in settings."
        return handle_vcvideo(bot, token, channel_id, args, state)

    elif cmd in ["mq", "mquality", "quality"]:
        return handle_music_quality(bot, token, channel_id, args, state, update_state_func)

    # ── VIDEO DOWNLOADER ──
    elif cmd in ["vdl", "vdownload"]:
        if not state.get("video_enabled", True):
            lines = ["VIDEO MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "VIDEO DISABLED", "Video downloader module is currently disabled in settings."
        return handle_video_download(bot, token, channel_id, args, state, author_id)

    elif cmd in ["vsearch", "searchvideo"]:
        if not state.get("video_enabled", True):
            lines = ["VIDEO MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "VIDEO DISABLED", "Video downloader module is currently disabled in settings."
        return handle_video_search(bot, token, channel_id, args, state, author_id)

    elif cmd in ["vs", "vselect", "vn"]:
        if not state.get("video_enabled", True):
            lines = ["VIDEO MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "VIDEO DISABLED", "Video downloader module is currently disabled in settings."
        return handle_video_select(bot, token, channel_id, args, state, author_id)

    elif cmd in ["vq", "vquality"]:
        return handle_video_quality(bot, token, channel_id, args, state, update_state_func)

    elif cmd == "minfo":
        if not state.get("music_enabled", True):
            lines = ["MUSIC MODULE DISABLED", "──────────────────────────────────────────", "Status: MODULE IS OFF"]
            return lines, "MUSIC DISABLED", "Music module is currently disabled in settings."
        return handle_music_info(bot, token, channel_id, args, state)

    elif cmd in ["mqueue", "queue"]:
        return handle_music_queue(bot, token, channel_id, args, state)

    elif cmd in ["mstop", "stopmusic", "vcstop"]:
        return handle_music_stop(bot, token, channel_id, state, guild_id=guild_id)

    elif cmd in ["skip", "mskip"]:
        return handle_music_skip(bot, token, channel_id, state, guild_id=guild_id)

    # ── PLUG-AND-PLAY COGS (e.g. .save, .saved, custom cogs) ──
    mgr = get_cog_manager()
    cog_entry = mgr.get_command_entry(cmd)
    if cog_entry and getattr(cog_entry, "owner_only", False):
        bot_uid = str((safe_session_user(getattr(bot, "gateway", None)) or {}).get("id") or "")
        if not is_owner_authorized(author_id, token, self_id=bot_uid or None):
            lines = [
                f"Command '{prefix}{cmd}' is owner-only in PUBLIC mode.",
                "Ask the account owner or switch back to PRIVATE.",
            ]
            return lines, "OWNER ONLY COMMAND", f"Command `{prefix}{cmd}` is restricted to the account owner."

    cog_ctx = CogContext(
        cmd=cmd,
        args=args,
        content=content,
        prefix=prefix,
        state=state,
        token=token,
        channel_id=channel_id,
        author_id=author_id,
        author_name=author_name,
        guild_id=guild_id,
        bot=bot,
        update_state=update_state_func,
        message=raw_msg or {},
    )
    found_cog, cog_result = mgr.dispatch_command(cmd, cog_ctx)
    if found_cog:
        return cog_result

    return handle_unknown_command(cmd, prefix)



def execute(content, prefix, state, token, channel_id, author_id, author_name, bot, update_state_func, guild_id=None, raw_msg=None):
    args = content[len(prefix):].split()
    if not args:
        return

    cmd = args[0]
    res = dispatch_command(
        cmd, args, content, prefix, state, token, channel_id, author_id, author_name, bot, update_state_func, guild_id=guild_id, raw_msg=raw_msg
    )
    
    components = None
    auto_delete_delay = 0
    if res is None:
        return
    if len(res) == 5:
        lines, card_title, text_msg, components, auto_delete_delay = res
    elif len(res) == 4:
        lines, card_title, text_msg, components = res
    elif len(res) == 3:
        lines, card_title, text_msg = res
    else:
        return

    if lines is None and card_title is None and text_msg is None:
        return

    reply_mid = str((raw_msg or {}).get("id") or "") or None
    if lines and card_title:
        send_ascii_animated(
            token,
            channel_id,
            cmd,
            card_title,
            lines,
            extra_text=text_msg or "",
            bot=bot,
            reply_to_message_id=reply_mid if guild_id else None,
            guild_id=guild_id,
        )
    elif text_msg:
        send_text_to_discord(token, channel_id, strip_emojis(text_msg), bot=bot)
