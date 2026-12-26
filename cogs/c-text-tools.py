"""
cogs/c-text-tools.py — Text & Formatting Tools cog for STORM GOD.
Commands: .ascii, .mock, .spoiler, .embed
"""

from PIL import Image, ImageDraw, ImageFont

from cogs._shared import ascii_clean, clamp_text
from utils import read_config

COG = {
    "name": "c-text-tools",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "Text & formatting tools: ASCII art banners, mock-case, spoilers, and ASCII embeds.",
    "enabled": True,
}

_RAMP = " .:-=+*#%@"


def _render_ascii_art(text: str, max_width: int = 44) -> list:
    clean = ascii_clean(text).strip()[:28] or "STORM"
    max_width = max(18, min(64, int(max_width or 44)))
    font = None
    for size in (20, 16):
        try:
            font = ImageFont.load_default(size=size)
            break
        except TypeError:
            font = ImageFont.load_default()
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    tmp = Image.new("L", (400, 60), 0)
    draw = ImageDraw.Draw(tmp)
    bbox = draw.textbbox((0, 0), clean, font=font)
    tw = max(8, (bbox[2] - bbox[0]) + 4)
    th = max(8, (bbox[3] - bbox[1]) + 4)

    img = Image.new("L", (tw, th), 0)
    ImageDraw.Draw(img).text((2 - bbox[0], 2 - bbox[1]), clean, fill=255, font=font)

    scale_w = min(max_width, max(len(clean) * 6, tw * 2))
    scale_h = max(6, min(14, int(round(scale_w * (th / max(1, tw)) * 0.55))))
    resized = img.resize((scale_w, scale_h))

    rows = []
    for y in range(scale_h):
        line_chars = []
        for x in range(scale_w):
            px = resized.getpixel((x, y))
            ch = "#" if px > 90 else ("*" if px > 35 else " ")
            line_chars.append(ch)
        row = "".join(line_chars).rstrip()
        rows.append(row if row else " ")
    # Trim leading/trailing empty rows
    while rows and not rows[0].strip():
        rows.pop(0)
    while rows and not rows[-1].strip():
        rows.pop()
    return rows or [f"# {clean} #"]


def handle_ascii(ctx):
    cfg = read_config()
    try:
        width = int(cfg.get("text_ascii_width") or 44)
    except Exception:
        width = 44
    text = " ".join(ctx.args[1:]).strip()
    if not text:
        return [f"Usage: {ctx.prefix}ascii <text>"], "ASCII ART", f"Usage: `{ctx.prefix}ascii <text>`"
    art_lines = _render_ascii_art(text, max_width=width)
    block = "\n".join(art_lines)
    return art_lines, "ASCII ART", f"```text\n{block}\n```"


def handle_mock(ctx):
    text = " ".join(ctx.args[1:]).strip()
    if not text:
        return [f"Usage: {ctx.prefix}mock <text>"], "MOCK CASE", f"Usage: `{ctx.prefix}mock <text>`"
    out = []
    idx = 0
    for ch in ascii_clean(text):
        if ch.isalpha():
            out.append(ch.lower() if idx % 2 == 0 else ch.upper())
            idx += 1
        else:
            out.append(ch)
    mocked = "".join(out)
    return [f"Input : {clamp_text(text, 80)}", f"Mocked: {clamp_text(mocked, 120)}"], "MOCK CASE", mocked


def handle_spoiler(ctx):
    if len(ctx.args) < 2:
        return [f"Usage: {ctx.prefix}spoiler [word] <text>"], "SPOILER", f"Usage: `{ctx.prefix}spoiler [word] <text>`"
    sub = ctx.args[1].lower()
    if sub in ("word", "words") and len(ctx.args) > 2:
        words = [ascii_clean(w) for w in ctx.args[2:] if ascii_clean(w)]
        tagged = " ".join(f"||{w}||" for w in words)
    else:
        raw = ascii_clean(" ".join(ctx.args[1:]).strip())
        tagged = f"||{raw}||"
    return [f"Spoiler Length: {len(tagged)} chars", clamp_text(tagged, 120)], "SPOILER BLOCK", tagged


def handle_embed(ctx):
    raw = ascii_clean(" ".join(ctx.args[1:]).strip())
    if not raw:
        usage = f"Usage: {ctx.prefix}embed <title> | <description> | [footer]"
        return [usage], "ASCII EMBED", usage
    parts = [p.strip() for p in raw.split("|")]
    title = parts[0] if parts and parts[0] else "NOTICE"
    desc = parts[1] if len(parts) > 1 and parts[1] else title
    footer = parts[2] if len(parts) > 2 else ""

    lines = [
        f"+-- [ {clamp_text(title.upper(), 44)} ] --+",
        clamp_text(desc, 220),
    ]
    if footer:
        lines.append(f"+-- {clamp_text(footer, 48)} --+")
    md_parts = [f"> **{clamp_text(title, 80)}**", f"> {clamp_text(desc, 900)}"]
    if footer:
        md_parts.append(f"> *-- {clamp_text(footer, 80)}*")
    return lines, f"EMBED: {title.upper()[:36]}", "\n".join(md_parts)


def setup(registry):
    registry.register_command(
        "ascii",
        handle_ascii,
        aliases=["asciiart", "bannertext"],
        desc="Convert text into pure-ASCII banner art.",
        usage=".ascii <text>",
        category="modular",
    )
    registry.register_command(
        "mock",
        handle_mock,
        aliases=["spongebob", "mockcase"],
        desc="Convert text into alternating mOcK cAsE.",
        usage=".mock <text>",
        category="modular",
    )
    registry.register_command(
        "spoiler",
        handle_spoiler,
        aliases=["spoil", "sp"],
        desc="Wrap full text or individual words in Discord ||spoiler|| tags.",
        usage=".spoiler [word] <text>",
        category="modular",
    )
    registry.register_command(
        "embed",
        handle_embed,
        aliases=["box", "card"],
        desc="Format title | description | footer into a clean pure-ASCII Discord embed.",
        usage=".embed <title> | <description> | [footer]",
        category="modular",
    )
