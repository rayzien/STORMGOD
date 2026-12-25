"""
cogs/extract.py — Plug-and-play Web Video Extractor Cog for STORM GOD.

Give it any public webpage URL and it extracts downloadable / streamable video
sources using:
  1. yt-dlp format & manifest extractor (1000+ supported websites)
  2. Generic HTML scanner fallback (<video>, <source>, og:video,
     twitter:player:stream, JSON-LD VideoObject, <iframe> embeds,
     and embedded .m3u8 / .mpd / .mp4 / .webm / .mov / .mkv URLs)

Commands:
  .extract <url>            (aliases: .vextract, .ext, .stream)
  .extract n | p            Paginate extracted stream list
  .extract raw <num>        Output plain direct stream URL for VLC/mpv/browser
  .extract dl <num...>      Download extracted stream(s) to downloads/video/
  .extract audio <num...>   Download audio only from extracted stream(s)
  .xdl <num...>             Shortcut for .extract dl <num...>
"""
import html
import ipaddress
import json
import math
import re
import socket
import subprocess
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

from commands.media_engine import (
    detect_source_name,
    format_duration,
    format_filesize,
    is_url,
    start_download_job,
)

COG = {
    "name": "extract",
    "version": "1.0.0",
    "author": "stormgod",
    "description": "Extract downloadable/streamable videos from any public website URL",
    "enabled": True,
}

# Per-(channel_id, author_id) extraction session cache
EXTRACT_SESSIONS = {}

PER_PAGE = 8
MAX_HTML_BYTES = 2 * 1024 * 1024  # 2 MB cap for generic HTML parsing
REQUEST_TIMEOUT = 12
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_MEDIA_URL_RE = re.compile(
    r"""https?://[^\s"'<>\\]+?\.(?:m3u8|mpd|mp4|webm|mov|mkv|m4v)(?:\?[^\s"'<>\\]*)?""",
    re.IGNORECASE,
)

_EMBED_HOST_HINTS = (
    "youtube.com/embed/",
    "youtube-nocookie.com/embed/",
    "player.vimeo.com/video/",
    "dailymotion.com/embed/",
    "player.twitch.tv/",
    "streamable.com/",
    "iframe.mediadelivery.net/",
    "fast.wistia.net/",
    "vidyard.com/",
)

_DIRECT_VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".m4v")
_MANIFEST_EXTS = (".m3u8", ".mpd")


def _trim(text, limit):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)] + "..."


def _is_public_url(url):
    """Basic SSRF guard: allow only public http(s) URLs (no loopback/private/link-local IPs)."""
    if not is_url(url):
        return False, "Only http:// and https:// URLs are supported."
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        return False, "URL is missing a hostname."
    if host.lower() in ("localhost", "localhost.localdomain"):
        return False, "Localhost URLs are not allowed."

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False, f"Could not resolve hostname '{host}'."
    except Exception as e:
        return False, f"Hostname check failed: {e}"

    nat64_net = ipaddress.IPv6Network("64:ff9b::/96")
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        # Unwrap IPv4-mapped IPv6 (::ffff:a.b.c.d) and NAT64 (64:ff9b::a.b.c.d)
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            elif ip in nat64_net:
                ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False, "Private or local network URLs are not allowed."
    return True, ""


def _guess_kind(url, content_type=""):
    path = (urlparse(url).path or "").lower()
    ct = (content_type or "").lower()
    if path.endswith(".m3u8") or "mpegurl" in ct:
        return "HLS", 2
    if path.endswith(".mpd") or "dash+xml" in ct:
        return "DASH", 3
    if any(path.endswith(ext) for ext in _DIRECT_VIDEO_EXTS) or ct.startswith("video/"):
        return "MP4" if path.endswith(".mp4") or "mp4" in ct else "VIDEO", 1
    if any(h in url.lower() for h in _EMBED_HOST_HINTS):
        return "EMBED", 4
    return "STREAM", 3


class _VideoHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser extracting video/source/meta/iframe/JSON-LD."""

    def __init__(self):
        super().__init__()
        self.title = ""
        self._in_title = False
        self._in_ld_json = False
        self._ld_buf = []
        self.candidates = []  # (url, kind_hint, label)
        self.embeds = []
        self.ld_json_blocks = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}

        if t == "title":
            self._in_title = True

        elif t == "script":
            if "ld+json" in ad.get("type", "").lower():
                self._in_ld_json = True
                self._ld_buf = []

        elif t in ("video", "source"):
            src = ad.get("src") or ad.get("data-src") or ad.get("data-url") or ""
            mime = ad.get("type", "")
            label = ad.get("label") or ad.get("title") or ad.get("res") or mime or ""
            if src:
                self.candidates.append((src, mime, label))

        elif t == "meta":
            key = (ad.get("property") or ad.get("name") or "").lower()
            val = ad.get("content", "")
            if val and key in (
                "og:video",
                "og:video:url",
                "og:video:secure_url",
                "twitter:player:stream",
                "twitter:player",
            ):
                kind_hint = "embed" if key == "twitter:player" else ad.get("content_type", "")
                if key == "og:title" and not self.title:
                    self.title = val
                self.candidates.append((val, kind_hint, key))
            elif val and key in ("og:title", "twitter:title") and not self.title:
                self.title = val

        elif t == "iframe":
            src = ad.get("src") or ad.get("data-src") or ""
            if src:
                self.embeds.append(src)

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "script" and self._in_ld_json:
            self._in_ld_json = False
            raw = "".join(self._ld_buf).strip()
            if raw:
                self.ld_json_blocks.append(raw)
            self._ld_buf = []

    def handle_data(self, data):
        if self._in_title and data:
            self.title += data
        elif self._in_ld_json and data:
            self._ld_buf.append(data)


def _walk_ld_json(obj, found):
    """Collects VideoObject contentUrl / embedUrl / name from JSON-LD."""
    if isinstance(obj, list):
        for item in obj:
            _walk_ld_json(item, found)
    elif isinstance(obj, dict):
        otype = str(obj.get("@type", "")).lower()
        name = str(obj.get("name") or "")
        if "video" in otype or obj.get("contentUrl") or obj.get("embedUrl"):
            if obj.get("contentUrl"):
                found.append((str(obj["contentUrl"]), obj.get("encodingFormat", ""), name or "VideoObject"))
            if obj.get("embedUrl"):
                found.append((str(obj["embedUrl"]), "embed", name or "VideoObject embed"))
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk_ld_json(v, found)


def _extract_via_ytdlp(url, timeout=25):
    """
    Uses yt-dlp (--dump-single-json) to extract direct downloadable/streamable formats.
    Returns (title, source, duration_str, items: list[dict], error_msg).
    """
    data = None
    err_msg = ""

    # 1. Python module if installed
    try:
        import yt_dlp
        from commands.media_engine import _build_ydl_base_opts
        opts = _build_ydl_base_opts(url, referer=url)
        opts["skip_download"] = True
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=False)
            if data and "entries" in data and data["entries"]:
                data = data["entries"][0]
    except ImportError:
        pass
    except Exception as e:
        err_msg = str(e)

    # 2. Subprocess CLI fallback
    if data is None:
        try:
            proc = subprocess.run(
                [
                    "yt-dlp",
                    "--dump-single-json",
                    "--no-warnings",
                    "--no-playlist",
                    "--extractor-args", "youtube:player_client=android_vr,android,web,tv",
                    "--referer", url,
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if proc.returncode == 0 and proc.stdout:
                parsed = json.loads(proc.stdout)
                if "entries" in parsed and parsed["entries"]:
                    parsed = parsed["entries"][0]
                data = parsed
            else:
                lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
                err_msg = lines[-1] if lines else f"yt-dlp exit {proc.returncode}"
        except subprocess.TimeoutExpired:
            err_msg = "yt-dlp timed out"
        except FileNotFoundError:
            err_msg = "yt-dlp not installed"
        except Exception as e:
            err_msg = str(e)

    if not data:
        return "", detect_source_name(url), "N/A", [], err_msg

    title = data.get("title") or "Untitled Video"
    source = detect_source_name(data.get("extractor_key") or data.get("webpage_url") or url)
    duration_str = format_duration(data.get("duration"))
    formats = data.get("formats") or []
    items = []
    seen_urls = set()

    # Prefer muxed video+audio streams first, then high-res video streams, then HLS/DASH
    scored = []
    for fmt in formats:
        f_url = fmt.get("url") or ""
        if not is_url(f_url) or f_url in seen_urls:
            continue
        vcodec = fmt.get("vcodec") or "none"
        acodec = fmt.get("acodec") or "none"
        has_v = vcodec != "none"
        has_a = acodec != "none"
        if not has_v and not has_a:
            continue

        height = fmt.get("height") or 0
        ext = (fmt.get("ext") or "").lower()
        proto = (fmt.get("protocol") or "").lower()
        size = fmt.get("filesize") or fmt.get("filesize_approx") or 0

        if has_v and has_a:
            kind = f"{ext.upper()} (V+A)" if ext else "V+A"
            tier = 0
        elif has_v and "m3u8" in proto:
            kind = "HLS"
            tier = 1
        elif has_v:
            kind = f"{ext.upper()} (video)" if ext else "VIDEO"
            tier = 2
        else:
            kind = f"{ext.upper()} (audio)" if ext else "AUDIO"
            tier = 4

        res_label = f"{height}p" if height else (fmt.get("format_note") or ("audio" if not has_v else "auto"))
        if fmt.get("fps") and height:
            res_label += f"{int(fmt['fps'])}" if int(fmt["fps"]) >= 50 else ""

        scored.append((tier, -height, -size, {
            "url": f_url,
            "page_url": data.get("webpage_url") or url,
            "kind": kind,
            "quality": res_label,
            "ext": ext or "mp4",
            "size_str": format_filesize(size) if size else "N/A",
            "label": fmt.get("format") or res_label,
            "dl_target": data.get("webpage_url") or url,
            "has_video": has_v,
        }))
        seen_urls.add(f_url)

    scored.sort(key=lambda x: (x[0], x[1], x[2]))
    items = [entry for _, _, _, entry in scored[:20]]

    # Fallback if yt-dlp returned a single direct url without formats list
    if not items and is_url(data.get("url") or ""):
        direct_url = data["url"]
        kind, _ = _guess_kind(direct_url)
        items.append({
            "url": direct_url,
            "page_url": data.get("webpage_url") or url,
            "kind": kind,
            "quality": f"{data.get('height')}p" if data.get("height") else "auto",
            "ext": data.get("ext") or "mp4",
            "size_str": format_filesize(data.get("filesize") or data.get("filesize_approx") or 0) if (data.get("filesize") or data.get("filesize_approx")) else "N/A",
            "label": title,
            "dl_target": direct_url,
            "has_video": True,
        })

    return title, source, duration_str, items, ""


def _extract_via_html(url):
    """
    Generic public webpage scanner for HTML5 video tags, OpenGraph,
    JSON-LD VideoObject, iframe embeds, and embedded .m3u8/.mpd/.mp4 URLs.
    """
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
    try:
        r = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT, stream=True, allow_redirects=True)
    except Exception as e:
        return "", detect_source_name(url), "N/A", [], f"Request failed: {e}"

    # Verify redirect destination stays public
    if r.url and r.url != url:
        ok, reason = _is_public_url(r.url)
        if not ok:
            r.close()
            return "", detect_source_name(url), "N/A", [], f"Blocked redirect: {reason}"

    final_url = r.url or url
    source = detect_source_name(final_url)
    ct = (r.headers.get("Content-Type") or "").lower()

    if r.status_code in (401, 403):
        r.close()
        return "", source, "N/A", [], f"Website denied access (HTTP {r.status_code}; may require login or block automated fetches)."
    if r.status_code >= 400:
        r.close()
        return "", source, "N/A", [], f"Website returned HTTP {r.status_code}."

    # Direct media URL case (e.g., https://example.com/movie.mp4 or stream.m3u8)
    if (
        ct.startswith("video/")
        or "mpegurl" in ct
        or "dash+xml" in ct
        or any((urlparse(final_url).path or "").lower().endswith(ext) for ext in (_DIRECT_VIDEO_EXTS + _MANIFEST_EXTS))
    ):
        size_hdr = int(r.headers.get("Content-Length") or 0)
        r.close()
        kind, _ = _guess_kind(final_url, ct)
        ext = (urlparse(final_url).path.rsplit(".", 1)[-1] if "." in urlparse(final_url).path else "mp4")[:6]
        return (
            urlparse(final_url).path.rsplit("/", 1)[-1] or "Direct Media",
            source,
            "N/A",
            [{
                "url": final_url,
                "page_url": final_url,
                "kind": kind,
                "quality": "direct",
                "ext": ext,
                "size_str": format_filesize(size_hdr) if size_hdr else "N/A",
                "label": kind,
                "dl_target": final_url,
                "has_video": True,
            }],
            "",
        )

    # Read bounded HTML body
    chunks = []
    read_bytes = 0
    try:
        for chunk in r.iter_content(chunk_size=16384):
            chunks.append(chunk)
            read_bytes += len(chunk)
            if read_bytes >= MAX_HTML_BYTES:
                break
    finally:
        r.close()

    raw_html = b"".join(chunks).decode(r.encoding or "utf-8", errors="replace")

    parser = _VideoHTMLParser()
    try:
        parser.feed(raw_html)
    except Exception:
        pass

    title = re.sub(r"\s+", " ", html.unescape(parser.title)).strip() or source
    found_raw = list(parser.candidates)

    for block in parser.ld_json_blocks:
        try:
            obj = json.loads(block)
            _walk_ld_json(obj, found_raw)
        except Exception:
            pass

    for emb in parser.embeds:
        full_emb = urljoin(final_url, html.unescape(emb).strip())
        if any(h in full_emb.lower() for h in _EMBED_HOST_HINTS):
            found_raw.append((full_emb, "embed", "iframe embed"))

    # Regex sweep over unescaped HTML/inline JS for direct media & manifests
    unescaped = html.unescape(raw_html).replace("\\/", "/")
    for match in _MEDIA_URL_RE.findall(unescaped):
        found_raw.append((match, "", "embedded URL"))

    items = []
    seen = set()
    scored = []

    for raw_cand, hint, label in found_raw:
        cand = html.unescape(str(raw_cand or "")).strip().strip("'\"")
        if not cand or cand.startswith("blob:") or cand.startswith("data:"):
            continue
        full_url = urljoin(final_url, cand)
        if not is_url(full_url) or full_url in seen:
            continue
        seen.add(full_url)

        if hint == "embed" or any(h in full_url.lower() for h in _EMBED_HOST_HINTS):
            kind, rank = "EMBED", 4
        else:
            kind, rank = _guess_kind(full_url, hint)
            # Ignore non-media generic meta URLs that aren't video/manifest/embed
            if rank == 3 and not any(
                (urlparse(full_url).path or "").lower().endswith(e) for e in (_DIRECT_VIDEO_EXTS + _MANIFEST_EXTS)
            ) and not (hint or "").lower().startswith("video/"):
                continue

        ext_guess = ""
        path_lower = (urlparse(full_url).path or "").lower()
        for e in (".mp4", ".webm", ".mov", ".mkv", ".m4v", ".m3u8", ".mpd"):
            if path_lower.endswith(e):
                ext_guess = e.lstrip(".")
                break
        if not ext_guess:
            ext_guess = "embed" if kind == "EMBED" else "mp4"

        scored.append((rank, {
            "url": full_url,
            "page_url": final_url,
            "kind": kind,
            "quality": label[:18] if label else kind,
            "ext": ext_guess,
            "size_str": "N/A",
            "label": _trim(label or kind, 30),
            "dl_target": full_url,
            "has_video": True,
        }))

    scored.sort(key=lambda x: x[0])
    items = [entry for _, entry in scored[:25]]

    # If HTML found only an embed URL (e.g., Vimeo/YouTube iframe), try yt-dlp on the first embed
    if items and all(i["kind"] == "EMBED" for i in items):
        emb_url = items[0]["url"]
        ok, _ = _is_public_url(emb_url)
        if ok:
            et, es, ed, e_items, _ = _extract_via_ytdlp(emb_url, timeout=18)
            if e_items:
                return et or title, es or source, ed, e_items, ""

    if not items:
        return title, source, "N/A", [], "No publicly exposed video or stream URLs found on that page."
    return title, source, "N/A", items, ""


def extract_videos_from_url(url):
    """
    Runs yt-dlp first, falling back to generic HTML scanning for ordinary websites.
    Returns dict: {ok, url, title, source, duration_str, method, items, error}
    """
    ok, reason = _is_public_url(url)
    if not ok:
        return {"ok": False, "url": url, "title": "", "source": "", "duration_str": "N/A", "method": "", "items": [], "error": reason}

    # Try yt-dlp first (fast & rich for 1000+ supported sites)
    title, source, dur, items, yt_err = _extract_via_ytdlp(url)
    if items:
        return {
            "ok": True,
            "url": url,
            "title": title,
            "source": source,
            "duration_str": dur,
            "method": "yt-dlp",
            "items": items,
            "error": "",
        }

    # Fallback: generic HTML / manifest scanner
    h_title, h_source, h_dur, h_items, h_err = _extract_via_html(url)
    if h_items:
        return {
            "ok": True,
            "url": url,
            "title": h_title,
            "source": h_source,
            "duration_str": h_dur,
            "method": "html-scan",
            "items": h_items,
            "error": "",
        }

    combined_err = h_err or yt_err or "No video streams found."
    return {
        "ok": False,
        "url": url,
        "title": h_title or title,
        "source": h_source or source,
        "duration_str": "N/A",
        "method": "none",
        "items": [],
        "error": _trim(combined_err, 180),
    }


def _format_extract_page(session, prefix):
    items = session["items"]
    total = len(items)
    total_pages = max(1, math.ceil(total / PER_PAGE))
    page = max(1, min(session.get("page", 1), total_pages))
    session["page"] = page

    start_idx = (page - 1) * PER_PAGE
    end_idx = min(start_idx + PER_PAGE, total)
    page_items = items[start_idx:end_idx]

    lines = [
        f"Title: {_trim(session['title'], 42)}",
        f"Source: {session['source']} | Via: {session['method']} | Dur: {session['duration_str']}",
        f"Streams: {total} | Page {page}/{total_pages}",
        "──────────────────────────────────────────",
    ]
    text_lines = [
        f"🌐 **[ VIDEO EXTRACTOR — {_trim(session['title'], 60)} ]**",
        f"Source: `{session['source']}` | Method: `{session['method']}` | Duration: `{session['duration_str']}` | Page **{page}/{total_pages}**\n",
    ]

    for idx, item in enumerate(page_items, start=start_idx + 1):
        lines.append(f"{idx:>2}. [{item['kind']}] {item['quality']} | {item['ext']} | {item['size_str']}")
        lines.append(f"    {_trim(item['url'], 54)}")
        text_lines.append(
            f"**{idx}.** `{item['kind']}` `{item['quality']}` (`{item['ext']}`, `{item['size_str']}`) — "
            f"[Direct Stream Link]({item['url']})"
        )

    lines.append("──────────────────────────────────────────")
    lines.append(f"Download: {prefix}extract dl 1  |  Audio: {prefix}extract audio 1")
    lines.append(f"Raw URL:  {prefix}extract raw 1 |  Pages: {prefix}extract n / p")
    text_lines.append(
        f"\n• Download video: `{prefix}extract dl 1` (or `{prefix}xdl 1`)\n"
        f"• Download audio: `{prefix}extract audio 1`\n"
        f"• Copy raw stream URL: `{prefix}extract raw 1`\n"
        f"• Pages: `{prefix}extract n` / `{prefix}extract p`"
    )
    return lines, f"EXTRACTED VIDEOS ({page}/{total_pages})", "\n".join(text_lines)


def _parse_indices(tokens, max_len):
    out = []
    seen = set()
    for tok in tokens:
        for part in str(tok).split(","):
            p = part.strip()
            if p.isdigit():
                n = int(p)
                if 1 <= n <= max_len and (n - 1) not in seen:
                    seen.add(n - 1)
                    out.append(n - 1)
    return out


def handle_extract(ctx):
    """
    .extract <url>
    .extract n | p
    .extract raw <num>
    .extract dl <num...>
    .extract audio <num...>
    """
    prefix = ctx.prefix
    args = ctx.args
    sess_key = (ctx.channel_id, ctx.author_id)

    if len(args) < 2:
        lines = [
            "WEB VIDEO EXTRACTOR",
            "──────────────────────────────────────────",
            f"Extract:  {prefix}extract <website url>",
            f"Download: {prefix}extract dl <num>  (or {prefix}xdl <num>)",
            f"Audio:    {prefix}extract audio <num>",
            f"Raw URL:  {prefix}extract raw <num>",
            f"Pages:    {prefix}extract n  |  {prefix}extract p",
            "──────────────────────────────────────────",
            "Works with yt-dlp sites + HTML5/HLS/DASH/OG pages.",
        ]
        text_msg = (
            f"🌐 **[ WEB VIDEO EXTRACTOR ]**\n"
            f"• `{prefix}extract <url>` — Extract downloadable & streamable video URLs from any public webpage\n"
            f"• `{prefix}extract dl <num>` (or `{prefix}xdl <num>`) — Download extracted stream\n"
            f"• `{prefix}extract audio <num>` — Download audio only\n"
            f"• `{prefix}extract raw <num>` — Print raw stream URL (for VLC, mpv, browser)\n"
            f"• `{prefix}extract n` / `{prefix}extract p` — Turn pages"
        )
        return lines, "WEB VIDEO EXTRACTOR", text_msg

    sub = args[1].lower()

    # Handle session actions (n / p / raw / dl / audio)
    if sub in ("n", "next", "p", "prev", "previous", "raw", "link", "dl", "download", "audio", "mp3"):
        session = EXTRACT_SESSIONS.get(sess_key)
        if not session or not session.get("items"):
            return (
                [f"No active extract session. Run {prefix}extract <url> first."],
                "NO EXTRACT SESSION",
                f"❌ No active extraction session. Run `{prefix}extract <url>` first.",
            )
        items = session["items"]
        total_pages = max(1, math.ceil(len(items) / PER_PAGE))

        if sub in ("n", "next"):
            if session["page"] >= total_pages:
                return [f"Already on last page ({session['page']}/{total_pages})."], "LAST PAGE", f"ℹ️ Already on last page (**{session['page']}/{total_pages}**)."
            session["page"] += 1
            return _format_extract_page(session, prefix)

        if sub in ("p", "prev", "previous"):
            if session["page"] <= 1:
                return [f"Already on first page (1/{total_pages})."], "FIRST PAGE", "ℹ️ Already on first page (**1**)."
            session["page"] -= 1
            return _format_extract_page(session, prefix)

        if sub in ("raw", "link"):
            idxs = _parse_indices(args[2:], len(items))
            if not idxs:
                return [f"Usage: {prefix}extract raw <1-{len(items)}>"], "EXTRACT RAW", f"Usage: `{prefix}extract raw <1-{len(items)}>`"
            chosen = items[idxs[0]]
            # Return text-only so user can copy/paste the direct stream URL cleanly
            return None, None, f"[URL] **Stream #{idxs[0] + 1}** (`{chosen['kind']}` `{chosen['quality']}`):\n{chosen['url']}"

        if sub in ("dl", "download", "audio", "mp3"):
            idxs = _parse_indices(args[2:], len(items))
            if not idxs:
                return [f"Usage: {prefix}extract {sub} <1-{len(items)}>"], "EXTRACT DOWNLOAD", f"Usage: `{prefix}extract {sub} <1-{len(items)}>`"
            media_type = "music" if sub in ("audio", "mp3") else "video"
            quality = ctx.state.get("music_quality", "high") if media_type == "music" else ctx.state.get("video_quality", "1080p")
            dl_items = [
                {
                    "target": items[i]["dl_target"] if items[i]["kind"] != "EMBED" else items[i]["url"],
                    "title": f"{session['title']} [{items[i]['quality']}]",
                    "referer": session.get("url") or "",
                }
                for i in idxs
            ]
            return start_download_job(
                bot=ctx.bot,
                token=ctx.token,
                channel_id=ctx.channel_id,
                items=dl_items,
                media_type=media_type,
                quality=quality,
                prefix=prefix,
            )

    # Otherwise treat args[1] as website URL
    target_url = args[1].strip()
    if not target_url.startswith(("http://", "https://")) and "." in target_url and " " not in target_url:
        target_url = "https://" + target_url

    result = extract_videos_from_url(target_url)
    if not result["ok"]:
        lines = [
            f"URL: {_trim(target_url, 48)}",
            "──────────────────────────────────────────",
            "Status: NO VIDEO EXTRACTED",
            f"Reason: {_trim(result['error'], 50)}",
        ]
        text_msg = f"❌ Could not extract video from `{target_url}`.\n• Reason: `{result['error']}`"
        return lines, "EXTRACTION FAILED", text_msg

    session = {
        "url": result["url"],
        "title": result["title"],
        "source": result["source"],
        "duration_str": result["duration_str"],
        "method": result["method"],
        "items": result["items"],
        "page": 1,
    }
    EXTRACT_SESSIONS[sess_key] = session
    return _format_extract_page(session, prefix)


def handle_xdl(ctx):
    """Shortcut: .xdl <num...> -> .extract dl <num...>"""
    new_args = [ctx.args[0], "dl"] + ctx.args[1:]
    ctx.args = new_args
    return handle_extract(ctx)


def setup(registry):
    registry.register_command(
        "extract",
        handle_extract,
        aliases=["vextract", "ext", "stream"],
        desc="Extract downloadable/streamable video URLs from any public website.",
        usage=".extract <url | dl <n> | audio <n> | raw <n> | n | p>",
    )
    registry.register_command(
        "xdl",
        handle_xdl,
        desc="Download stream(s) from the last .extract result.",
        usage=".xdl <num> [num2 ...]",
    )
