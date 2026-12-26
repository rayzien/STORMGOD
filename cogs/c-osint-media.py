"""
cogs/c-osint-media.py — OSINT Media, Files & Web Archives cog.
Commands: .exif, .revimg, .wayback, .gistsearch
"""

import io
import re
from urllib.parse import quote

from PIL import ExifTags, Image
import requests

import awake_engine
from cogs._shared import DEFAULT_UA, ascii_clean, clamp_text, safe_public_get
from utils import read_config

COG = {
    "name": "c-osint-media",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "osint",
    "description": "EXIF metadata inspector, reverse image search generator, Wayback Machine snapshots, and public code/gist search.",
    "enabled": True,
}


def _cfg_timeout() -> int:
    try:
        return max(3, min(30, int(read_config().get("osint_http_timeout") or 10)))
    except Exception:
        return 10


def _json_get(url: str, params=None, timeout: int = 8):
    ua = str(read_config().get("osint_user_agent") or DEFAULT_UA).strip() or DEFAULT_UA
    try:
        r = requests.get(url, headers={"User-Agent": ua}, params=params, timeout=timeout)
        if r.status_code >= 400:
            return False, f"HTTP {r.status_code}"
        return True, r.json()
    except Exception as e:
        return False, str(e)


def _extract_image_url(ctx) -> str:
    if len(ctx.args) > 1 and ctx.args[1].startswith(("http://", "https://")):
        return ctx.args[1].strip()
    ref = (ctx.message or {}).get("referenced_message") or {}
    for container in (ctx.message or {}, ref):
        for att in (container.get("attachments") or []):
            if att.get("url"):
                return str(att["url"]).strip()
        for emb in (container.get("embeds") or []):
            if isinstance(emb, dict):
                img = emb.get("image") or emb.get("thumbnail") or {}
                if img.get("url"):
                    return str(img["url"]).strip()
    return ""


def _gps_to_deg(vals) -> float:
    try:
        d = float(vals[0])
        m = float(vals[1])
        s = float(vals[2])
        return round(d + (m / 60.0) + (s / 3600.0), 6)
    except Exception:
        return 0.0


def handle_exif(ctx):
    img_url = _extract_image_url(ctx)
    if not img_url:
        usage = f"Reply to an image or pass URL: {ctx.prefix}exif <image_url>"
        return [usage], "EXIF INSPECTOR", usage

    ok, meta_or_err, img_bytes = safe_public_get(img_url, timeout=_cfg_timeout(), max_bytes=8_000_000, as_bytes=True)
    if not ok or not img_bytes:
        return [f"Blocked or download failed: {meta_or_err}"], "EXIF INSPECTOR", str(meta_or_err)

    try:
        im = Image.open(io.BytesIO(img_bytes))
    except Exception as e:
        return [f"Not a readable image ({e})."], "EXIF INSPECTOR", f"Image parse error: `{e}`"

    lines = [
        f"Format : {im.format or '?'} | Size: {im.width}x{im.height} | Mode: {im.mode}",
    ]
    exif_data = None
    try:
        exif_data = im.getexif()
    except Exception:
        exif_data = None

    found_tags = {}
    if exif_data:
        for tag_id, val in exif_data.items():
            tag_name = ExifTags.TAGS.get(tag_id, f"Tag_{tag_id}")
            if isinstance(val, (bytes, bytearray)):
                continue
            found_tags[tag_name] = clamp_text(str(val), 80)
        try:
            exif_ifd = exif_data.get_ifd(0x8769)
            for tag_id, val in (exif_ifd or {}).items():
                tag_name = ExifTags.TAGS.get(tag_id, f"Tag_{tag_id}")
                if not isinstance(val, (bytes, bytearray)):
                    found_tags[tag_name] = clamp_text(str(val), 80)
        except Exception:
            pass
        try:
            gps_ifd = exif_data.get_ifd(0x8825)
            if gps_ifd and 2 in gps_ifd and 4 in gps_ifd:
                lat = _gps_to_deg(gps_ifd[2]) * (-1 if gps_ifd.get(1) == "S" else 1)
                lon = _gps_to_deg(gps_ifd[4]) * (-1 if gps_ifd.get(3) == "W" else 1)
                found_tags["GPS"] = f"{lat}, {lon}"
        except Exception:
            pass

    if not found_tags:
        lines.append("No EXIF metadata embedded (Discord re-uploads usually strip EXIF; try uncompressed URL).")
    else:
        priority_keys = ["Make", "Model", "Software", "DateTimeOriginal", "DateTime", "LensModel", "GPS"]
        ordered = [k for k in priority_keys if k in found_tags] + [k for k in sorted(found_tags) if k not in priority_keys]
        for k in ordered[:14]:
            lines.append(f"  {k:<16}: {found_tags[k]}")
    return lines, "EXIF METADATA", "\n".join(lines)


def handle_revimg(ctx):
    img_url = _extract_image_url(ctx)
    if not img_url:
        usage = f"Reply to an image or run {ctx.prefix}revimg <image_url>"
        return [usage], "REVERSE IMAGE SEARCH", usage
    enc = quote(img_url, safe="")
    lens = f"https://lens.google.com/uploadbyurl?url={enc}"
    yandex = f"https://yandex.com/images/search?rpt=imageview&url={enc}"
    tineye = f"https://tineye.com/search?url={enc}"
    saucenao = f"https://saucenao.com/search.php?url={enc}"
    lines = [
        f"Source  : {clamp_text(img_url, 90)}",
        f"Lens    : {lens}",
        f"Yandex  : {yandex}",
        f"TinEye  : {tineye}",
        f"SauceNAO: {saucenao}",
    ]
    md = (
        f"**Reverse Image Search Links**\n"
        f"- Google Lens: {lens}\n"
        f"- Yandex: {yandex}\n"
        f"- TinEye: {tineye}\n"
        f"- SauceNAO: {saucenao}"
    )
    return lines, "REVERSE IMAGE SEARCH", md


def _fmt_wb_ts(ts: str) -> str:
    s = re.sub(r"\D", "", str(ts or ""))
    if len(s) >= 8:
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}" + (f" {s[8:10]}:{s[10:12]}" if len(s) >= 12 else "")
    return s or "?"


def handle_wayback(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}wayback <url>"
        return [usage], "WAYBACK MACHINE", usage
    raw = ctx.args[1].strip()
    if not raw.startswith(("http://", "https://")):
        raw = f"https://{raw}"
    if not awake_engine.is_safe_public_url(raw, resolve_dns=True):
        return [f"Blocked unsafe URL: {raw}"], "WAYBACK MACHINE", f"Blocked unsafe/private URL `{raw}`."
    tmo = _cfg_timeout()

    ok_av, av_data = _json_get("https://archive.org/wayback/available", params={"url": raw}, timeout=tmo)
    ok_old, old_rows = _json_get(
        "https://web.archive.org/cdx/search/cdx",
        params={"url": raw, "output": "json", "fl": "timestamp,original", "limit": "1", "collapse": "timestamp:6"},
        timeout=tmo,
    )

    closest = (((av_data.get("archived_snapshots") or {}).get("closest")) if ok_av and isinstance(av_data, dict) else None) or {}
    oldest_ts = ""
    oldest_url = ""
    if ok_old and isinstance(old_rows, list) and len(old_rows) >= 2 and isinstance(old_rows[1], list):
        oldest_ts = str(old_rows[1][0] or "")
        orig = str(old_rows[1][1] or raw)
        if oldest_ts:
            oldest_url = f"https://web.archive.org/web/{oldest_ts}/{orig}"

    if not closest.get("available") and not oldest_url:
        return [f"No Wayback Machine captures found for {raw}."], "WAYBACK MACHINE", f"No archived snapshots found for `{raw}`."

    lines = [f"Target : {raw}"]
    links = []
    if oldest_url:
        lines.append(f"Oldest : {_fmt_wb_ts(oldest_ts)} -> {oldest_url}")
        links.append(f"Oldest ({_fmt_wb_ts(oldest_ts)}): {oldest_url}")
    if closest.get("available") and closest.get("url"):
        lines.append(f"Newest : {_fmt_wb_ts(closest.get('timestamp'))} -> {closest['url']}")
        links.append(f"Newest ({_fmt_wb_ts(closest.get('timestamp'))}): {closest['url']}")
    return lines, "WAYBACK MACHINE ARCHIVES", "\n".join(links)


def handle_gistsearch(ctx):
    q = " ".join(ctx.args[1:]).strip()
    if not q:
        usage = f"Usage: {ctx.prefix}gistsearch <keyword | user:handle>"
        return [usage], "PUBLIC CODE & GIST SEARCH", usage
    tmo = _cfg_timeout()

    hits = []
    user_m = re.match(r"^user:([A-Za-z0-9\-]+)$", q, re.I)
    if user_m:
        u = user_m.group(1)
        ok_g, gdata = _json_get(f"https://api.github.com/users/{quote(u)}/gists", params={"per_page": "8"}, timeout=tmo)
        if ok_g and isinstance(gdata, list):
            for g in gdata[:8]:
                files = ", ".join((g.get("files") or {}).keys())
                hits.append((ascii_clean(g.get("description") or files or g.get("id")), g.get("html_url", "")))
    else:
        ok_r, rdata = _json_get("https://api.github.com/search/repositories", params={"q": q, "per_page": "6", "sort": "updated"}, timeout=tmo)
        if ok_r and isinstance(rdata, dict):
            for item in (rdata.get("items") or [])[:6]:
                hits.append((f"{ascii_clean(item.get('full_name'))} - {clamp_text(item.get('description') or '', 45)}", item.get("html_url", "")))
        ok_gp, gpdata = _json_get("https://grep.app/api/search", params={"q": q}, timeout=tmo)
        if ok_gp and isinstance(gpdata, dict):
            for item in ((gpdata.get("hits") or {}).get("hits") or [])[:4]:
                repo = (item.get("repo") or {}).get("raw") or ""
                path = (item.get("path") or {}).get("raw") or ""
                if repo:
                    hits.append((f"[grep.app] {repo}/{path}", f"https://github.com/{repo}/blob/HEAD/{path}"))

    if not hits:
        return [f"No public code/gist matches found for '{ascii_clean(q)}'."], "CODE / GIST SEARCH", f"No public matches for `{ascii_clean(q)}`."
    lines = [f"Public Code & Gist Matches for '{ascii_clean(q)}' ({len(hits)}):"]
    links = []
    for i, (label, url) in enumerate(hits[:10], 1):
        lines.append(f"  {i}. {clamp_text(label, 78)}")
        if url:
            links.append(f"{i}. {label}: {url}")
    return lines, "PUBLIC CODE & GIST SEARCH", "\n".join(links[:6])


def setup(registry):
    registry.register_command("exif", handle_exif, aliases=["exifdata", "imgmeta"], desc="Extract camera, software, timestamp, and GPS EXIF metadata from images.", usage=".exif [image_url]", category="osint")
    registry.register_command("revimg", handle_revimg, aliases=["reverseimg", "lens"], desc="Generate Google Lens, Yandex, TinEye, and SauceNAO reverse image links.", usage=".revimg [image_url]", category="osint")
    registry.register_command("wayback", handle_wayback, aliases=["archive", "ia"], desc="Check Internet Archive Wayback Machine for oldest & newest snapshots.", usage=".wayback <url>", category="osint")
    registry.register_command("gistsearch", handle_gistsearch, aliases=["pastesearch", "codesearch"], desc="Search public GitHub repos/gists and grep.app public code indexes.", usage=".gistsearch <keyword | user:name>", category="osint")
