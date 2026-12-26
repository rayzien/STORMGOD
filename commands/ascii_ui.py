"""
commands/ascii_ui.py — Pure-ASCII Box & Text-Based Animation Renderer for STORMGOD.
Sends clean ASCII frames and live edit-in-place text animations to Discord without images or emojis.
"""
import re
import threading
import time

import utils

_EMOJI_MAP = {
    "✅": "[+]",
    "☑️": "[+]",
    "✔️": "[+]",
    "❌": "[x]",
    "❎": "[x]",
    "🛑": "[STOP]",
    "⚠️": "[!]",
    "⚠": "[!]",
    "ℹ️": "[i]",
    "ℹ": "[i]",
    "🎵": "[AUDIO]",
    "🎶": "[AUDIO]",
    "🎧": "[AUDIO]",
    "🎬": "[VIDEO]",
    "📹": "[VIDEO]",
    "🔊": "[VC]",
    "🔇": "[MUTE]",
    "🎤": "[VOICE]",
    "🎙️": "[MIC]",
    "🎙": "[MIC]",
    "💤": "[AFK]",
    "🤖": "[AUTO]",
    "🎯": "[SNIPE]",
    "💾": "[SAVE]",
    "🔎": "[FIND]",
    "🔍": "[FIND]",
    "🟢": "[ON]",
    "🔴": "[OFF]",
    "🟡": "[IDLE]",
    "▶️": "[>]",
    "▶": "[>]",
    "◀": "[<]",
    "⏭️": "[>>]",
    "⏭": "[>>]",
    "⏹️": "[STOP]",
    "⏹": "[STOP]",
    "❤️": "<3",
    "♥️": "<3",
    "♥": "<3",
    "⚡": "[*]",
    "◈": "*",
    "★": "*",
    "✦": "*",
    "⭐": "*",
    "🌟": "*",
    "💎": "[+]",
    "🎁": "[+]",
    "🧩": "[COG]",
    "🎨": "[ART]",
    "😎": ":)",
    "📦": "[BOX]",
    "🗑️": "[DEL]",
    "🗑": "[DEL]",
    "📋": "[LIST]",
    "🔗": "[URL]",
    "🌐": "[WEB]",
    "👤": "[USER]",
    "🕒": "[TIME]",
    "⏱️": "[DUR]",
    "⏱": "[DUR]",
    "👁️": "[VIEW]",
    "👁": "[VIEW]",
    "🎚️": "[QUAL]",
    "🎚": "[QUAL]",
    "📁": "[FILE]",
    "🔄": "[~]",
    "❓": "[?]",
    "🔑": "[KEY]",
    "💡": "[TIP]",
    "💬": "[MSG]",
    "📌": "[PIN]",
    "♫": "[~]",
    "⚙": "[*]",
    "⚙️": "[*]",
    "•": "-",
    "─": "-",
    "═": "=",
    "│": "|",
    "┌": "+",
    "┐": "+",
    "└": "+",
    "┘": "+",
    "├": "+",
    "┤": "+",
    "┼": "+",
    "╔": "+",
    "╗": "+",
    "╚": "+",
    "╝": "+",
}

_RULE_RE = re.compile(r"^[\-=─═+|]{6,}$")
_URL_RE = re.compile(r"https?://[^\s<>)\]]+", re.IGNORECASE)


def strip_emojis(text):
    """Replaces Unicode emojis and pictographs with crisp ASCII tokens."""
    if not text:
        return ""
    s = str(text)
    for k, v in _EMOJI_MAP.items():
        if k in s:
            s = s.replace(k, v)
    out = []
    for ch in s:
        code = ord(ch)
        if code <= 127 or ch in ("—", "–", "…"):
            out.append(ch)
        elif code == 0xFE0F or code == 0x200D:
            continue
        elif 0x2500 <= code <= 0x257F:
            out.append("-")
    return "".join(out)


def _fit_line(line, width):
    clean = strip_emojis(line).rstrip()
    if _RULE_RE.match(clean.strip()):
        return None
    if len(clean) > width:
        return clean[: max(1, width - 3)] + "..."
    return clean


def format_ascii_box(title, lines, width=54):
    """Formats a framed ASCII terminal box wrapped in a markdown code block."""
    clean_title = strip_emojis(title or "STORMGOD").strip().upper()
    if len(clean_title) > width - 8:
        clean_title = clean_title[: max(4, width - 11)] + "..."

    inner_lines = []
    for raw in (lines or []):
        fitted = _fit_line(raw, width)
        if fitted is None:
            inner_lines.append(("SEP", ""))
        else:
            inner_lines.append(("TXT", fitted))

    content_w = max(width, len(clean_title) + 8)
    for kind, val in inner_lines:
        if kind == "TXT" and len(val) > content_w:
            content_w = min(68, len(val))

    top_fill = max(2, content_w - len(clean_title) - 5)
    top_border = f"+--- {clean_title} " + ("-" * top_fill) + "+"
    sep_border = "+" + ("-" * (content_w + 2)) + "+"
    bot_border = "+" + ("-" * (content_w + 2)) + "+"

    out = ["```text", top_border]
    for kind, val in inner_lines:
        if kind == "SEP":
            out.append(sep_border)
        else:
            if len(val) > content_w:
                val = val[: content_w - 3] + "..."
            out.append(f"| {val.ljust(content_w)} |")
    out.append(bot_border)
    out.append("```")
    return "\n".join(out)


def extract_clickable_footer(extra_text):
    """
    Preserves clickable http(s) URLs, Discord channel/user mentions (<#...>/<@...>),
    and explicit Download/Stream/Jump lines cleanly outside the ASCII code block.
    """
    if not extra_text:
        return ""
    cleaned = strip_emojis(extra_text)
    footer_lines = []
    seen = set()
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        urls = _URL_RE.findall(line)
        has_mention = "<#" in line or "<@" in line
        if urls or has_mention:
            norm = re.sub(r"\s+", " ", line).strip()
            if norm not in seen:
                seen.add(norm)
                footer_lines.append(norm)
    if not footer_lines:
        return ""
    return "\n".join(footer_lines[:12])


def render_ascii_response(title, lines, extra_text=""):
    """Renders an ASCII box plus any clickable URLs/mentions cleanly below it."""
    if not lines or not title:
        return strip_emojis(extra_text or "")
    box_lines = list(lines or [])
    footer = extract_clickable_footer(extra_text)
    footer_lines = footer.splitlines() if footer else []

    def _assemble():
        bx = format_ascii_box(title, box_lines)
        ft = "\n".join(footer_lines)
        return f"{bx}\n{ft}" if ft else bx

    msg = _assemble()
    # Shrink box lines cleanly on whole-line boundaries first
    while len(msg) > 1940 and len(box_lines) > 3:
        box_lines = box_lines[:-2] + ["... (truncated)"]
        msg = _assemble()
    # If clickable footer is huge, drop trailing footer lines rather than slicing a URL or code fence
    while len(msg) > 1940 and len(footer_lines) > 1:
        footer_lines.pop()
        msg = _assemble()
    if len(msg) > 1940 and footer_lines:
        footer_lines = []
        msg = _assemble()
    if len(msg) > 1940:
        bx_lines = format_ascii_box(title, box_lines).splitlines()
        while len("\n".join(bx_lines)) > 1940 and len(bx_lines) > 5:
            bx_lines.pop(-3)
        msg = "\n".join(bx_lines)
    return msg


def _build_anim_frame(title, step_idx, label):
    spin = ["|", "/", "-", "\\"][step_idx % 4]
    bars = [
        "[==>-------]",
        "[=====>----]",
        "[========>-]",
        "[##########]",
    ]
    bar = bars[min(step_idx, len(bars) - 1)]
    clean_label = strip_emojis(label or "Processing command...")[:46]
    return format_ascii_box(title or "STORMGOD", [f"[{spin}] {bar} {clean_label}"], width=52)


def send_ascii_animated(token, channel_id, cmd_name, title, lines, extra_text="", bot=None, reply_to_message_id=None, guild_id=None):
    """
    Sends an ASCII framed response with real-time edit-in-place text animation on live Discord.
    Falls back cleanly to single-message `utils.send_text_to_discord` when running under tests/mocks.
    """
    final_msg = render_ascii_response(title, lines, extra_text=extra_text)
    if not final_msg:
        return False

    # Respect monkeypatched utils.send_text_to_discord OR commands.send_text_to_discord
    import commands as _commands_pkg
    orig = getattr(utils, "_ORIG_SEND_TEXT", None)
    utils_fn = getattr(utils, "send_text_to_discord", None)
    pkg_fn = getattr(_commands_pkg, "send_text_to_discord", None)
    utils_patched = orig is not None and utils_fn is not orig
    pkg_patched = orig is not None and pkg_fn is not None and pkg_fn is not orig
    if utils_patched or pkg_patched or not utils.normalize_token(token):
        fn = pkg_fn if pkg_patched else utils_fn
        return (fn or utils_fn)(token, channel_id, final_msg, bot=bot)

    frame1 = _build_anim_frame(title or cmd_name.upper(), 0, f"Running .{cmd_name}...")
    ok, msg_id = utils.send_text_message_with_id(
        token,
        channel_id,
        frame1,
        bot=None,
        reply_to_message_id=reply_to_message_id,
        guild_id=guild_id,
        header_bot=bot,
    )
    if not ok or not msg_id:
        return utils.send_text_to_discord(token, channel_id, final_msg, bot=bot, reply_to_message_id=reply_to_message_id, guild_id=guild_id)

    def _animate():
        try:
            time.sleep(0.28)
            frame2 = _build_anim_frame(title or cmd_name.upper(), 2, f"Rendering .{cmd_name} output...")
            utils.edit_text_message(token, channel_id, msg_id, frame2, bot=bot)
            time.sleep(0.45)
            chunks = utils._chunk_discord_text(final_msg, max_len=1950)
            if chunks:
                edited = utils.edit_text_message(token, channel_id, msg_id, chunks[0], bot=bot)
                if not edited:
                    utils.send_text_to_discord(
                        token,
                        channel_id,
                        final_msg,
                        bot=bot,
                        reply_to_message_id=reply_to_message_id,
                        guild_id=guild_id,
                    )
                    return
                for extra_chunk in chunks[1:]:
                    utils.send_text_to_discord(token, channel_id, extra_chunk, bot=bot)
        except Exception:
            try:
                utils.send_text_to_discord(
                    token,
                    channel_id,
                    final_msg,
                    bot=bot,
                    reply_to_message_id=reply_to_message_id,
                    guild_id=guild_id,
                )
            except Exception:
                pass

    threading.Thread(target=_animate, daemon=True).start()
    return True
