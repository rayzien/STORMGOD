"""
commands/media_engine.py — Shared multi-source yt-dlp search, pagination,
quality management, and async downloader engine for STORM GOD (music & video).
"""
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

from utils import BASE_DIR, send_file_to_discord

# Per-(channel_id, author_id) search session caches
SEARCH_SESSIONS = {
    "music": {},
    "video": {},
}

DOWNLOAD_DIRS = {
    "music": os.path.join(BASE_DIR, "downloads", "music"),
    "video": os.path.join(BASE_DIR, "downloads", "video"),
}

MEDIA_HISTORY_DB = os.path.join(BASE_DIR, "data", "media_history.db")
_MEDIA_HIST_LOCK = threading.RLock()
LAST_DOWNLOADED_MEDIA = {}  # channel_id -> record dict


def _media_hist_conn():
    os.makedirs(os.path.dirname(MEDIA_HISTORY_DB), exist_ok=True)
    conn = sqlite3.connect(MEDIA_HISTORY_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS media_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_type TEXT NOT NULL,
            title TEXT,
            uploader TEXT,
            source TEXT,
            quality TEXT,
            duration_str TEXT,
            size_str TEXT,
            size_bytes INTEGER DEFAULT 0,
            filename TEXT,
            filepath TEXT,
            url TEXT,
            downloaded_at TEXT
        )
        """
    )
    conn.commit()
    return conn


def record_download_history(media_type, res, channel_id=None):
    """Persists a completed music/video download to Supabase storm_media_history (SQLite fallback)."""
    record = {
        "media_type": media_type,
        "title": str(res.get("title") or ""),
        "uploader": str(res.get("uploader") or "Unknown"),
        "source": str(res.get("source") or "Web"),
        "quality": str(res.get("quality") or ""),
        "duration_str": str(res.get("duration_str") or "N/A"),
        "size_str": str(res.get("size_str") or "0 B"),
        "size_bytes": int(res.get("size_bytes") or 0),
        "filename": str(res.get("filename") or ""),
        "filepath": str(res.get("filepath") or ""),
        "url": str(res.get("url") or ""),
        "downloaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }
    if channel_id:
        LAST_DOWNLOADED_MEDIA[str(channel_id)] = record
    LAST_DOWNLOADED_MEDIA["_global"] = record

    try:
        import supabase_db
        if supabase_db.is_enabled():
            ok, _ = supabase_db.add_media_history(record)
            if ok:
                return
    except Exception:
        pass

    with _MEDIA_HIST_LOCK:
        conn = _media_hist_conn()
        try:
            conn.execute(
                """
                INSERT INTO media_history (
                    media_type, title, uploader, source, quality, duration_str,
                    size_str, size_bytes, filename, filepath, url, downloaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["media_type"], record["title"], record["uploader"],
                    record["source"], record["quality"], record["duration_str"],
                    record["size_str"], record["size_bytes"], record["filename"],
                    record["filepath"], record["url"], record["downloaded_at"],
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_media_history_rows(media_type=None, limit=60):
    try:
        import supabase_db
        if supabase_db.is_enabled():
            ok, total, rows = supabase_db.list_media_history(media_type=media_type, limit=limit)
            if ok:
                return total, rows
    except Exception:
        pass

    with _MEDIA_HIST_LOCK:
        conn = _media_hist_conn()
        try:
            if media_type in ("music", "video"):
                total = conn.execute("SELECT COUNT(*) AS c FROM media_history WHERE media_type = ?", (media_type,)).fetchone()["c"]
                rows = [dict(r) for r in conn.execute("SELECT * FROM media_history WHERE media_type = ? ORDER BY id DESC LIMIT ?", (media_type, limit)).fetchall()]
            else:
                total = conn.execute("SELECT COUNT(*) AS c FROM media_history").fetchone()["c"]
                rows = [dict(r) for r in conn.execute("SELECT * FROM media_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
            return total, rows
        finally:
            conn.close()


def clear_all_media_history():
    try:
        import supabase_db
        if supabase_db.is_enabled():
            ok, cnt = supabase_db.clear_media_history()
            if ok:
                return cnt
    except Exception:
        pass
    with _MEDIA_HIST_LOCK:
        conn = _media_hist_conn()
        try:
            cur = conn.execute("DELETE FROM media_history")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

DEFAULT_QUALITY = {
    "music": "high",
    "video": "1080p",
}

DEFAULT_SEARCH_COUNT = 25
DEFAULT_PER_PAGE = 10
MAX_DISCORD_UPLOAD_BYTES = 24 * 1024 * 1024  # Attempt upload up to 24 MB; 413 handled with audio fit/fallback
DISCORD_SAFE_UPLOAD_BYTES = 9_500_000      # Non-Nitro Discord servers cap uploads at ~10 MB
_YTDLP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _sanitize_http_referer(referer):
    s = str(referer or "").strip()
    if not s or any(c in s for c in ("\r", "\n", "\x00")):
        return ""
    return s if is_url(s) else ""


def _build_ydl_base_opts(target="", referer=""):
    """Shared yt-dlp options with resilient YouTube client fallbacks and optional cookie support."""
    headers = {"User-Agent": _YTDLP_UA}
    safe_ref = _sanitize_http_referer(referer)
    if safe_ref:
        headers["Referer"] = safe_ref
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 2,
        "http_headers": headers,
        "extractor_args": {
            "youtube": {
                "player_client": ["android_vr", "android", "web", "tv"],
            }
        },
    }
    cookie_path = (os.getenv("YT_DLP_COOKIES") or os.path.join(BASE_DIR, "cookies.txt")).strip()
    if cookie_path and os.path.isfile(cookie_path):
        opts["cookiefile"] = cookie_path
    return opts


def build_media_download_url(media_type, filename):
    """Returns a public HTTP download URL for a saved media file when hosted on Render/configured domain."""
    from urllib.parse import quote_plus
    base = (os.getenv("RENDER_EXTERNAL_URL") or os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    rel = f"/api/media/file?type={quote_plus(str(media_type))}&file={quote_plus(str(filename))}"
    return f"{base}{rel}" if base else rel


def compress_audio_for_discord(filepath, target_bytes=DISCORD_SAFE_UPLOAD_BYTES):
    """Re-encodes an oversized audio file into a compact MP3 under target_bytes using ffmpeg."""
    if not filepath or not os.path.exists(filepath) or not has_ffmpeg():
        return None
    base, _ = os.path.splitext(filepath)
    out_path = f"{base}.{uuid.uuid4().hex[:6]}.discord_fit.mp3"
    for bitrate in ("96k", "64k", "48k", "32k"):
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", filepath, "-vn", "-ac", "1", "-ar", "44100",
            "-c:a", "libmp3lame", "-b:a", bitrate, out_path,
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) <= target_bytes:
                return out_path
        except Exception:
            break
    if os.path.exists(out_path):
        try:
            os.remove(out_path)
        except OSError:
            pass
    return None

# Canonical music quality presets + aliases
MUSIC_QUALITY_PRESETS = {
    "highest": {
        "label": "Highest (320 kbps MP3)",
        "format": "bestaudio/best",
        "bitrate": "320k",
        "audio_format": "mp3",
        "audio_quality": "320K",
    },
    "flac": {
        "label": "Lossless (FLAC)",
        "format": "bestaudio/best",
        "bitrate": "lossless",
        "audio_format": "flac",
        "audio_quality": "0",
    },
    "high": {
        "label": "High (192 kbps MP3)",
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "bitrate": "192k",
        "audio_format": "mp3",
        "audio_quality": "192K",
    },
    "medium": {
        "label": "Medium (128 kbps MP3)",
        "format": "bestaudio[abr<=160]/bestaudio/best",
        "bitrate": "128k",
        "audio_format": "mp3",
        "audio_quality": "128K",
    },
    "low": {
        "label": "Low / Data Saver (64 kbps MP3)",
        "format": "worstaudio/bestaudio[abr<=96]/best",
        "bitrate": "64k",
        "audio_format": "mp3",
        "audio_quality": "64K",
    },
}

MUSIC_QUALITY_ALIASES = {
    "highest": "highest",
    "best": "highest",
    "max": "highest",
    "ultra": "highest",
    "320": "highest",
    "320k": "highest",
    "320kbps": "highest",
    "flac": "flac",
    "lossless": "flac",
    "high": "high",
    "192": "high",
    "192k": "high",
    "192kbps": "high",
    "default": "high",
    "medium": "medium",
    "med": "medium",
    "std": "medium",
    "standard": "medium",
    "128": "medium",
    "128k": "medium",
    "128kbps": "medium",
    "low": "low",
    "64": "low",
    "64k": "low",
    "64kbps": "low",
}

# Canonical video quality presets + aliases
VIDEO_QUALITY_PRESETS = {
    "highest": {
        "label": "Highest (Best / up to 4K)",
        "format": "bestvideo+bestaudio/best",
        "format_no_ffmpeg": "best[ext=mp4]/best",
        "resolution": "Best",
    },
    "1440p": {
        "label": "2K QHD (1440p)",
        "format": "bestvideo[height<=1440]+bestaudio/best[height<=1440]/best",
        "format_no_ffmpeg": "best[height<=1440][ext=mp4]/best[height<=1440]/best",
        "resolution": "1440p",
    },
    "1080p": {
        "label": "Full HD (1080p)",
        "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "format_no_ffmpeg": "best[height<=1080][ext=mp4]/best[height<=1080]/best",
        "resolution": "1080p",
    },
    "720p": {
        "label": "HD (720p)",
        "format": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
        "format_no_ffmpeg": "best[height<=720][ext=mp4]/best[height<=720]/best",
        "resolution": "720p",
    },
    "480p": {
        "label": "SD (480p)",
        "format": "bestvideo[height<=480]+bestaudio/best[height<=480]/best",
        "format_no_ffmpeg": "best[height<=480][ext=mp4]/best[height<=480]/best",
        "resolution": "480p",
    },
    "360p": {
        "label": "Data Saver (360p)",
        "format": "bestvideo[height<=360]+bestaudio/best[height<=360]/best",
        "format_no_ffmpeg": "best[height<=360][ext=mp4]/best[height<=360]/best",
        "resolution": "360p",
    },
    "low": {
        "label": "Lowest (Fastest / Smallest)",
        "format": "worstvideo+worstaudio/worst/best",
        "format_no_ffmpeg": "worst[ext=mp4]/worst/best",
        "resolution": "Lowest",
    },
}

VIDEO_QUALITY_ALIASES = {
    "highest": "highest",
    "best": "highest",
    "max": "highest",
    "ultra": "highest",
    "4k": "highest",
    "2160": "highest",
    "2160p": "highest",
    "1440": "1440p",
    "1440p": "1440p",
    "2k": "1440p",
    "1080": "1080p",
    "1080p": "1080p",
    "fhd": "1080p",
    "high": "1080p",
    "default": "1080p",
    "720": "720p",
    "720p": "720p",
    "hd": "720p",
    "medium": "720p",
    "med": "720p",
    "480": "480p",
    "480p": "480p",
    "sd": "480p",
    "360": "360p",
    "360p": "360p",
    "low": "low",
    "lowest": "low",
    "worst": "low",
    "240p": "low",
}

SEARCH_PREFIXES = {
    "yt": ("ytsearch", "YouTube"),
    "ytm": ("ytsearch", "YouTube Music"),
    "youtube": ("ytsearch", "YouTube"),
    "sc": ("scsearch", "SoundCloud"),
    "soundcloud": ("scsearch", "SoundCloud"),
    "bil": ("bilisearch", "Bilibili"),
    "bilibili": ("bilisearch", "Bilibili"),
    "dm": ("dailymotionsearch", "Dailymotion"),
    "dailymotion": ("dailymotionsearch", "Dailymotion"),
}

DOMAIN_SOURCE_MAP = {
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "music.youtube.com": "YouTube Music",
    "soundcloud.com": "SoundCloud",
    "bandcamp.com": "Bandcamp",
    "tiktok.com": "TikTok",
    "instagram.com": "Instagram",
    "twitter.com": "Twitter/X",
    "x.com": "Twitter/X",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "reddit.com": "Reddit",
    "redd.it": "Reddit",
    "twitch.tv": "Twitch",
    "vimeo.com": "Vimeo",
    "dailymotion.com": "Dailymotion",
    "bilibili.com": "Bilibili",
    "streamable.com": "Streamable",
    "pinterest.com": "Pinterest",
    "mixcloud.com": "Mixcloud",
    "open.spotify.com": "Spotify",
}

SUPPORTED_SITES_SUMMARY = "YouTube, SoundCloud, TikTok, Instagram, X, Reddit, Twitch, Vimeo, Bandcamp & 1000+ yt-dlp sites"


def is_url(text):
    t = (text or "").strip().lower()
    return t.startswith("http://") or t.startswith("https://")


def has_ffmpeg():
    return shutil.which("ffmpeg") is not None


def format_duration(seconds):
    if seconds is None:
        return "N/A"
    try:
        sec = int(seconds)
        if sec < 0:
            return "N/A"
        mins, s = divmod(sec, 60)
        hrs, mins = divmod(mins, 60)
        if hrs > 0:
            return f"{hrs}:{mins:02d}:{s:02d}"
        return f"{mins}:{s:02d}"
    except Exception:
        return "N/A"


def format_views(views):
    if views is None:
        return "N/A"
    try:
        v = int(views)
        if v >= 1_000_000_000:
            return f"{v / 1_000_000_000:.1f}B"
        if v >= 1_000_000:
            return f"{v / 1_000_000:.1f}M"
        if v >= 1_000:
            return f"{v / 1_000:.1f}K"
        return str(v)
    except Exception:
        return "N/A"


def format_filesize(num_bytes):
    if not num_bytes or num_bytes <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB"]
    size = float(num_bytes)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            return f"{size:.2f} {unit}" if unit in ("MB", "GB") else f"{size:.0f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def detect_source_name(url_or_extractor):
    if not url_or_extractor:
        return "Unknown"
    raw = str(url_or_extractor).strip()
    if is_url(raw):
        host = (urlparse(raw).hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if host in DOMAIN_SOURCE_MAP:
            return DOMAIN_SOURCE_MAP[host]
        for domain, label in DOMAIN_SOURCE_MAP.items():
            if host.endswith("." + domain):
                return label
        return host or "Web"
    lower = raw.lower()
    for key, label in [
        ("youtube", "YouTube"),
        ("ytsearch", "YouTube"),
        ("soundcloud", "SoundCloud"),
        ("scsearch", "SoundCloud"),
        ("tiktok", "TikTok"),
        ("instagram", "Instagram"),
        ("twitter", "Twitter/X"),
        ("facebook", "Facebook"),
        ("reddit", "Reddit"),
        ("twitch", "Twitch"),
        ("vimeo", "Vimeo"),
        ("dailymotion", "Dailymotion"),
        ("bilibili", "Bilibili"),
        ("bandcamp", "Bandcamp"),
        ("streamable", "Streamable"),
        ("mixcloud", "Mixcloud"),
        ("pinterest", "Pinterest"),
    ]:
        if key in lower:
            return label
    return raw.replace("Tab", "").replace("IE", "").strip() or "Web"


def normalize_quality(media_type, value):
    if not value:
        return None
    key = value.strip().lower()
    aliases = MUSIC_QUALITY_ALIASES if media_type == "music" else VIDEO_QUALITY_ALIASES
    return aliases.get(key)


def get_quality_preset(media_type, value):
    presets = MUSIC_QUALITY_PRESETS if media_type == "music" else VIDEO_QUALITY_PRESETS
    canonical = normalize_quality(media_type, value) or DEFAULT_QUALITY[media_type]
    return canonical, presets[canonical]


def get_presets_table(media_type):
    return MUSIC_QUALITY_PRESETS if media_type == "music" else VIDEO_QUALITY_PRESETS


def resolve_search_target(query, max_results=DEFAULT_SEARCH_COUNT):
    """
    Turns a user query into (yt_dlp_target, clean_query, source_label).
    Supports direct URLs, explicit yt-dlp search schemes (scsearch1:), and site prefixes (sc:, yt:, bil:, dm:).
    """
    q = (query or "").strip()
    if is_url(q):
        return q, q, detect_source_name(q)

    raw_scheme = re.match(r"^([a-z]+search\d*):(.+)$", q, re.IGNORECASE)
    if raw_scheme:
        scheme = raw_scheme.group(1).lower()
        rest = raw_scheme.group(2).strip()
        return f"{scheme}:{rest}", rest, detect_source_name(scheme)

    match = re.match(r"^([a-zA-Z]+):(.+)$", q)
    if match:
        pref = match.group(1).lower()
        rest = match.group(2).strip()
        if pref in SEARCH_PREFIXES and rest:
            search_scheme, label = SEARCH_PREFIXES[pref]
            return f"{search_scheme}{max_results}:{rest}", rest, label

    return f"ytsearch{max_results}:{q}", q, "YouTube"


def _normalize_entry(entry, fallback_source="YouTube"):
    if not entry:
        return None
    item_id = str(entry.get("id") or "")
    title = (entry.get("title") or "Untitled").strip()
    uploader = (
        entry.get("uploader")
        or entry.get("channel")
        or entry.get("creator")
        or "Unknown"
    )
    duration = entry.get("duration")
    views = entry.get("view_count")
    raw_url = entry.get("webpage_url") or entry.get("url") or ""
    if raw_url and not is_url(raw_url):
        if fallback_source == "YouTube" and item_id:
            raw_url = f"https://www.youtube.com/watch?v={item_id}"
        elif item_id and entry.get("ie_key", "").lower().startswith("youtube"):
            raw_url = f"https://www.youtube.com/watch?v={item_id}"
    if not raw_url and item_id and fallback_source == "YouTube":
        raw_url = f"https://www.youtube.com/watch?v={item_id}"

    source = detect_source_name(entry.get("extractor_key") or raw_url or fallback_source)
    return {
        "id": item_id,
        "title": title,
        "uploader": str(uploader).strip(),
        "duration": duration,
        "duration_str": format_duration(duration),
        "views": views,
        "views_str": format_views(views),
        "url": raw_url,
        "source": source,
    }


def _has_explicit_search_prefix(query):
    raw = str(query or "").strip().lower()
    if re.match(r"^[a-z]+search\d*:", raw):
        return True
    if ":" in raw:
        prefix = raw.split(":", 1)[0].strip()
        return prefix in SEARCH_PREFIXES
    return False


def perform_media_search(query, max_results=DEFAULT_SEARCH_COUNT, timeout=30):
    """
    Searches YouTube or another supported source via yt-dlp.
    Returns (results: list[dict], clean_query: str, source_label: str).
    """
    search_target, clean_query, source_label = resolve_search_target(query, max_results=max_results)
    if not clean_query:
        return [], "", source_label

    candidates = [(search_target, source_label)]
    has_explicit_prefix = _has_explicit_search_prefix(query)
    if not is_url(query) and not has_explicit_prefix:
        candidates.append((f"scsearch{max_results}:{clean_query}", "SoundCloud"))

    # 1. Try yt_dlp Python module if installed
    try:
        import yt_dlp
        for target_spec, cand_label in candidates:
            ydl_opts = _build_ydl_base_opts(target_spec)
            ydl_opts.update({
                "extract_flat": "in_playlist",
                "skip_download": True,
                "ignoreerrors": True,
                "default_search": "ytsearch",
            })
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(target_spec, download=False)
                    if info:
                        entries = info.get("entries") if "entries" in info else [info]
                        results = []
                        for entry in (entries or []):
                            item = _normalize_entry(entry, fallback_source=cand_label)
                            if item and item["url"]:
                                results.append(item)
                            if len(results) >= max_results:
                                break
                        if results:
                            return results, clean_query, cand_label
            except Exception as inner_e:
                print(f"[MEDIA ENGINE] yt_dlp search candidate failed ({target_spec}): {inner_e}")
    except ImportError:
        pass
    except Exception as e:
        print(f"[MEDIA ENGINE] yt_dlp module search fallback: {e}")

    # 2. Subprocess CLI fallback (always works with system yt-dlp)
    for target_spec, cand_label in candidates:
        try:
            cmd = [
                "yt-dlp",
                "--dump-single-json",
                "--flat-playlist",
                "--no-warnings",
                "--ignore-errors",
                "--playlist-end", str(max_results),
                "--default-search", "ytsearch",
                "--extractor-args", "youtube:player_client=android_vr,android,web,tv",
                target_spec,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if proc.stdout:
                data = json.loads(proc.stdout)
                entries = data.get("entries") if "entries" in data else [data]
                results = []
                for entry in (entries or []):
                    item = _normalize_entry(entry, fallback_source=cand_label)
                    if item and item["url"]:
                        results.append(item)
                    if len(results) >= max_results:
                        break
                if results:
                    return results, clean_query, cand_label
        except Exception as e:
            print(f"[MEDIA ENGINE] yt-dlp CLI search exception ({target_spec}): {e}")

    return [], clean_query, source_label


def parse_selection_tokens(tokens, max_len):
    """
    Parses selection args like ['1'], ['1', '2', '3', '4'], ['1,2,3'], ['1-4'], ['1', '3-5'].
    Returns (indices_0based: list[int], invalid_tokens: list[str]).
    """
    indices = []
    seen = set()
    invalid = []

    raw_parts = []
    for tok in tokens:
        for part in str(tok).split(","):
            p = part.strip()
            if p:
                raw_parts.append(p)

    for part in raw_parts:
        if re.fullmatch(r"\d+", part):
            num = int(part)
            if 1 <= num <= max_len:
                if (num - 1) not in seen:
                    seen.add(num - 1)
                    indices.append(num - 1)
            else:
                invalid.append(part)
        elif re.fullmatch(r"\d+-\d+", part):
            a_str, b_str = part.split("-", 1)
            a, b = int(a_str), int(b_str)
            if a < 1 or b < 1 or a > max_len or b > max_len:
                invalid.append(part)
                continue
            step = 1 if a <= b else -1
            for num in range(a, b + step, step):
                if (num - 1) not in seen:
                    seen.add(num - 1)
                    indices.append(num - 1)
        else:
            invalid.append(part)

    return indices, invalid


def save_search_session(media_type, channel_id, author_id, query, source, results, per_page=DEFAULT_PER_PAGE):
    session = {
        "query": query,
        "source": source,
        "results": results,
        "page": 1,
        "per_page": per_page,
    }
    SEARCH_SESSIONS[media_type][(channel_id, author_id)] = session
    return session


def get_search_session(media_type, channel_id, author_id):
    return SEARCH_SESSIONS[media_type].get((channel_id, author_id))


def _trim(text, limit):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)] + "..."


def format_search_page(session, prefix, media_type):
    """
    Renders a numbered search results page (1, 2, 3, 4...) for both glass card and Discord text.
    """
    results = session["results"]
    total = len(results)
    per_page = session.get("per_page", DEFAULT_PER_PAGE)
    total_pages = max(1, math.ceil(total / per_page))
    page = max(1, min(session.get("page", 1), total_pages))
    session["page"] = page

    start_idx = (page - 1) * per_page
    end_idx = min(start_idx + per_page, total)
    page_items = results[start_idx:end_idx]

    is_music = media_type == "music"
    select_cmd = "ms" if is_music else "vs"
    prev_alias = "mn p" if is_music else "vn p"
    label = "MUSIC" if is_music else "VIDEO"
    icon = "🎵" if is_music else "🎬"
    dl_cmd = "mdl" if is_music else "vdl"

    lines = [
        f"Query: {_trim(session['query'], 30)} | Source: {session['source']}",
        f"Page {page}/{total_pages} | Showing {start_idx + 1}-{end_idx} of {total}",
        "──────────────────────────────────────────",
    ]

    for idx, item in enumerate(page_items, start=start_idx + 1):
        num_str = f"{idx:>2}."
        title = _trim(item["title"], 44)
        dur = item["duration_str"]
        uploader = _trim(item["uploader"], 18)
        lines.append(f"{num_str} {title}")
        lines.append(f"    {uploader} | {dur} | {item['source']}")

    lines.append("──────────────────────────────────────────")
    lines.append(f"Next: {prefix}{select_cmd} n | Prev: {prefix}{select_cmd} p / {prefix}{prev_alias}")
    lines.append(f"Download: {prefix}{select_cmd} 1  OR  {prefix}{select_cmd} 1 2 3 4  OR  1-4")

    text_lines = [
        f"{icon} **[ {label} SEARCH — \"{_trim(session['query'], 50)}\" ]**",
        f"Source: `{session['source']}` | Page **{page}/{total_pages}** ({total} results)\n",
    ]
    for idx, item in enumerate(page_items, start=start_idx + 1):
        text_lines.append(
            f"**{idx}.** [{_trim(item['title'], 70)}]({item['url']}) — "
            f"`{_trim(item['uploader'], 22)}` | `{item['duration_str']}`"
        )
    text_lines.append(
        f"\nNavigate: `{prefix}{select_cmd} n` (next) | `{prefix}{select_cmd} p` or `{prefix}{prev_alias}` (prev)\n"
        f"Download: `{prefix}{select_cmd} 1` or `{prefix}{select_cmd} 1 2 3 4` or `{prefix}{select_cmd} 1-4`\n"
        f"Direct URL: `{prefix}{dl_cmd} <url>`"
    )

    card_title = f"{label} SEARCH PAGE {page}/{total_pages}"
    return lines, card_title, "\n".join(text_lines)


def build_quality_show(media_type, prefix, state):
    is_music = media_type == "music"
    state_key = "music_quality" if is_music else "video_quality"
    default_q = DEFAULT_QUALITY[media_type]
    current_raw = state.get(state_key, default_q)
    current_q, current_info = get_quality_preset(media_type, current_raw)
    presets = get_presets_table(media_type)
    q_cmd = "mq" if is_music else "vq"
    label = "MUSIC" if is_music else "VIDEO"
    icon = "🎚️" if is_music else "🎞️"

    lines = [
        f"Current Quality: {current_q.upper()} ({current_info['label']})",
        f"Default Quality: {default_q.upper()} ({presets[default_q]['label']})",
        "──────────────────────────────────────────",
        "Available Quality Presets:",
    ]

    for key, info in presets.items():
        tags = []
        if key == current_q:
            tags.append("ACTIVE")
        if key == default_q:
            tags.append("DEFAULT")
        tag_str = f" [{' / '.join(tags)}]" if tags else ""
        lines.append(f"  {key:<8} - {info['label']}{tag_str}")

    lines.append("──────────────────────────────────────────")
    if is_music:
        lines.append("Aliases: best/320k/max=highest | 192k=high | 128k=medium | 64k=low")
    else:
        lines.append("Aliases: best/4k/2160p=highest | 2k=1440p | fhd=1080p | hd=720p")
    lines.append(f"Set: {prefix}{q_cmd} set highest  |  Show: {prefix}{q_cmd} show")

    text_lines = [
        f"{icon} **[ {label} QUALITY SETTINGS ]**",
        f"• **Current:** `{current_q}` — {current_info['label']}",
        f"• **Default:** `{default_q}` — {presets[default_q]['label']}\n",
        "**All Presets:**",
    ]
    for key, info in presets.items():
        tags = []
        if key == current_q:
            tags.append("ACTIVE")
        if key == default_q:
            tags.append("DEFAULT")
        tag_str = f" **({' / '.join(tags)})**" if tags else ""
        text_lines.append(f"• `{key}` — {info['label']}{tag_str}")

    text_lines.append(
        f"\nChange: `{prefix}{q_cmd} set highest` (or `{prefix}{q_cmd} set <preset>`)\n"
        f"Check: `{prefix}{q_cmd} show`"
    )
    return lines, f"{label} QUALITY SETTINGS", "\n".join(text_lines)


def handle_quality_command(media_type, args, state, update_state_func):
    """
    Handles .mq / .mquality / .vq / .vquality:
      - <cmd>                  -> show all presets & default
      - <cmd> show             -> show all presets & default
      - <cmd> set <preset>     -> update quality setting
      - <cmd> <preset>         -> update quality setting (backwards compat)
    """
    prefix = state.get("prefix", ".")
    is_music = media_type == "music"
    q_cmd = "mq" if is_music else "vq"
    state_key = "music_quality" if is_music else "video_quality"
    label = "MUSIC" if is_music else "VIDEO"

    if len(args) < 2 or args[1].lower() in ("show", "list", "status", "view"):
        return build_quality_show(media_type, prefix, state)

    sub = args[1].lower()
    if sub == "set":
        if len(args) < 3:
            presets = ", ".join(get_presets_table(media_type).keys())
            lines = [
                f"{label} QUALITY SET",
                "──────────────────────────────────────────",
                f"Syntax: {prefix}{q_cmd} set <preset>",
                f"Presets: {presets}",
                f"Example: {prefix}{q_cmd} set highest",
            ]
            text_msg = f"Usage: `{prefix}{q_cmd} set <preset>` — Available: `{presets}`."
            return lines, f"{label} QUALITY USAGE", text_msg
        requested = args[2].lower()
    else:
        requested = sub

    canonical = normalize_quality(media_type, requested)
    if not canonical:
        presets = ", ".join(get_presets_table(media_type).keys())
        lines = [
            f"INVALID {label} QUALITY",
            "──────────────────────────────────────────",
            f"Unknown preset: {requested}",
            f"Valid: {presets}",
            f"Example: {prefix}{q_cmd} set highest",
        ]
        text_msg = (
            f"❌ Invalid {media_type} quality `{requested}`.\n"
            f"Valid presets: `{presets}`.\n"
            f"Example: `{prefix}{q_cmd} set highest`"
        )
        return lines, f"INVALID {label} QUALITY", text_msg

    update_state_func(state.get("token", ""), {state_key: canonical})
    info = get_presets_table(media_type)[canonical]
    default_q = DEFAULT_QUALITY[media_type]
    ffmpeg_note = ""
    if not has_ffmpeg():
        ffmpeg_note = "Note: ffmpeg not found; yt-dlp will use best native stream."

    lines = [
        f"{label} QUALITY UPDATED",
        "──────────────────────────────────────────",
        f"Active: {canonical.upper()} ({info['label']})",
        f"Default: {default_q.upper()}",
        f"Saved to config as {state_key}={canonical}",
    ]
    if ffmpeg_note:
        lines.append(ffmpeg_note)

    text_msg = (
        f"✅ **{label.title()} Quality updated to `{canonical}`** — {info['label']}\n"
        f"• Default preset: `{default_q}`\n"
        f"• Saved persistently (`{state_key}={canonical}`)."
    )
    if ffmpeg_note:
        text_msg += f"\n• ⚠️ {ffmpeg_note}"
    return lines, f"{label} QUALITY UPDATED", text_msg


def _build_download_cmd(target, media_type, canonical_quality, output_dir, is_direct_url, referer=""):
    ffmpeg_ok = has_ffmpeg()
    presets = get_presets_table(media_type)
    preset = presets[canonical_quality]
    out_template = os.path.join(output_dir, "%(title).70s [%(id)s].%(ext)s")

    cmd = [
        "yt-dlp",
        "--no-warnings",
        "--no-progress",
        "--restrict-filenames",
        "--no-playlist",
        "--extractor-args", "youtube:player_client=android_vr,android,web,tv",
        "--user-agent", _YTDLP_UA,
        "--print", "after_move:filepath",
        "-o", out_template,
    ]
    safe_ref = _sanitize_http_referer(referer)
    if safe_ref:
        cmd.extend(["--referer", safe_ref])

    if media_type == "music":
        cmd.extend(["-f", preset["format"]])
        if ffmpeg_ok:
            cmd.extend([
                "-x",
                "--audio-format", preset["audio_format"],
                "--audio-quality", preset["audio_quality"],
            ])
    else:
        fmt = preset["format"] if ffmpeg_ok else preset["format_no_ffmpeg"]
        cmd.extend(["-f", fmt])
        if ffmpeg_ok:
            cmd.extend(["--merge-output-format", "mp4"])

    cmd.extend(["--print", "%(.{id,title,uploader,channel,duration,webpage_url,extractor_key})j"])

    if not is_direct_url and not re.match(r"^[a-z]+search\d*:", target, re.IGNORECASE):
        target, _, _ = resolve_search_target(target, max_results=1)
    cmd.append(target)
    return cmd


def _parse_download_stdout(stdout):
    """
    Extracts (metadata_dict, filepath_str) from yt-dlp --print output.
    """
    meta = {}
    filepath = None
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("{") and line.endswith("}"):
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    meta = parsed
                    continue
            except Exception:
                pass
        if os.path.exists(line):
            filepath = line
    return meta, filepath


def _ffmpeg_extract_audio_url(direct_url, output_dir, canonical_q, preset, referer="", timeout=180):
    """Fallback using ffmpeg directly on a direct video/HLS/audio URL to extract MP3/audio."""
    if not has_ffmpeg() or not is_url(direct_url):
        return None
    slug = uuid.uuid4().hex[:10]
    ext = preset["audio_format"] if preset["audio_format"] in ("mp3", "flac") else "mp3"
    out_path = os.path.join(output_dir, f"extracted_{slug}.{ext}")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    safe_ref = _sanitize_http_referer(referer)
    if safe_ref:
        cmd.extend(["-headers", f"Referer: {safe_ref}\r\nUser-Agent: {_YTDLP_UA}\r\n"])
    else:
        cmd.extend(["-user_agent", _YTDLP_UA])
    cmd.extend(["-i", direct_url, "-vn"])
    if ext == "flac":
        cmd.extend(["-c:a", "flac"])
    else:
        cmd.extend(["-c:a", "libmp3lame", "-b:a", preset["bitrate"] if preset["bitrate"] != "lossless" else "320k"])
    cmd.append(out_path)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            size_bytes = os.path.getsize(out_path)
            return {
                "ok": True,
                "error": "",
                "filepath": out_path,
                "filename": os.path.basename(out_path),
                "size_bytes": size_bytes,
                "size_str": format_filesize(size_bytes),
                "title": os.path.basename(urlparse(direct_url).path) or f"Extracted Audio ({slug})",
                "uploader": detect_source_name(direct_url),
                "duration_str": "N/A",
                "url": direct_url,
                "source": detect_source_name(direct_url),
                "quality": canonical_q,
                "quality_label": preset["label"],
                "download_url": build_media_download_url("music", os.path.basename(out_path)),
            }
    except Exception:
        pass
    if os.path.exists(out_path):
        try:
            os.remove(out_path)
        except OSError:
            pass
    return None


def download_media(url_or_query, media_type, quality, timeout=300, referer=""):
    """
    Downloads a single audio or video item from YouTube, SoundCloud, or any yt-dlp/ffmpeg source.
    """
    target = (url_or_query or "").strip()
    if not target:
        return {"ok": False, "error": "Empty URL or query."}

    canonical_q, preset = get_quality_preset(media_type, quality)
    output_dir = DOWNLOAD_DIRS[media_type]
    os.makedirs(output_dir, exist_ok=True)
    direct = is_url(target)
    resolved_target, clean_q, source_label = resolve_search_target(target, max_results=1)
    has_explicit_prefix = _has_explicit_search_prefix(target)
    dl_candidates = [resolved_target]
    if not direct and not has_explicit_prefix and clean_q:
        dl_candidates.append(f"scsearch1:{clean_q}")

    last_err = ""

    # First try yt_dlp Python module if installed
    try:
        import yt_dlp
        ffmpeg_ok = has_ffmpeg()
        out_template = os.path.join(output_dir, "%(title).70s [%(id)s].%(ext)s")

        for dl_target in dl_candidates:
            final_paths = []

            def _hook(d):
                if d.get("status") == "finished" and d.get("filename"):
                    final_paths.append(d["filename"])

            ydl_opts = _build_ydl_base_opts(dl_target, referer=referer)
            ydl_opts.update({
                "outtmpl": out_template,
                "restrictfilenames": True,
                "progress_hooks": [_hook],
            })
            if media_type == "music":
                ydl_opts["format"] = preset["format"]
                if ffmpeg_ok:
                    ydl_opts["postprocessors"] = [{
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": preset["audio_format"],
                        "preferredquality": preset["audio_quality"].rstrip("K"),
                    }]
            else:
                ydl_opts["format"] = preset["format"] if ffmpeg_ok else preset["format_no_ffmpeg"]
                if ffmpeg_ok:
                    ydl_opts["merge_output_format"] = "mp4"

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(dl_target, download=True)
                    if info and "entries" in info and info["entries"]:
                        info = info["entries"][0]
                    if not info:
                        last_err = "No downloadable media found."
                        continue

                    filepath = None
                    requested = info.get("requested_downloads") or []
                    if requested and requested[0].get("filepath"):
                        filepath = requested[0]["filepath"]
                    elif final_paths:
                        cand = final_paths[-1]
                        if media_type == "music" and ffmpeg_ok:
                            base, _ = os.path.splitext(cand)
                            alt = f"{base}.{preset['audio_format']}"
                            filepath = alt if os.path.exists(alt) else cand
                        else:
                            filepath = cand
                    if not filepath or not os.path.exists(filepath):
                        last_err = "Download completed but file could not be located."
                        continue

                    size_bytes = os.path.getsize(filepath)
                    fname = os.path.basename(filepath)
                    page_url = info.get("webpage_url") or (target if direct else "")
                    source = detect_source_name(info.get("extractor_key") or page_url or source_label)
                    return {
                        "ok": True,
                        "error": "",
                        "filepath": filepath,
                        "filename": fname,
                        "size_bytes": size_bytes,
                        "size_str": format_filesize(size_bytes),
                        "title": info.get("title") or fname,
                        "uploader": info.get("uploader") or info.get("channel") or "Unknown",
                        "duration_str": format_duration(info.get("duration")),
                        "url": page_url,
                        "source": source,
                        "quality": canonical_q,
                        "quality_label": preset["label"],
                        "download_url": build_media_download_url(media_type, fname),
                    }
            except Exception as inner_e:
                last_err = str(inner_e)
                print(f"[MEDIA ENGINE] yt_dlp module download fallback ({dl_target}): {inner_e}")
    except ImportError:
        pass

    # Subprocess CLI fallback across candidates
    for dl_target in dl_candidates:
        cmd = _build_download_cmd(dl_target, media_type, canonical_q, output_dir, is_url(dl_target), referer=referer)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            last_err = f"Download timed out after {timeout}s."
            continue
        except FileNotFoundError:
            last_err = "yt-dlp is not installed on this machine."
            break
        except Exception as e:
            last_err = str(e)
            continue

        if proc.returncode != 0:
            err_lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
            last_err = _trim(err_lines[-1] if err_lines else f"yt-dlp exited with code {proc.returncode}", 180)
            continue

        meta, filepath = _parse_download_stdout(proc.stdout)
        if not filepath:
            item_id = meta.get("id")
            if item_id:
                for name in os.listdir(output_dir):
                    if f"[{item_id}]" in name and not name.endswith(".part"):
                        cand = os.path.join(output_dir, name)
                        if os.path.isfile(cand):
                            filepath = cand
                            break
        if filepath and os.path.exists(filepath):
            size_bytes = os.path.getsize(filepath)
            fname = os.path.basename(filepath)
            page_url = meta.get("webpage_url") or (target if direct else "")
            source = detect_source_name(meta.get("extractor_key") or page_url or source_label)
            return {
                "ok": True,
                "error": "",
                "filepath": filepath,
                "filename": fname,
                "size_bytes": size_bytes,
                "size_str": format_filesize(size_bytes),
                "title": meta.get("title") or fname,
                "uploader": meta.get("uploader") or meta.get("channel") or "Unknown",
                "duration_str": format_duration(meta.get("duration")),
                "url": page_url,
                "source": source,
                "quality": canonical_q,
                "quality_label": preset["label"],
                "download_url": build_media_download_url(media_type, fname),
            }

    # Final ffmpeg fallback when extracting audio from a direct stream/media URL
    if media_type == "music" and direct:
        ff_res = _ffmpeg_extract_audio_url(target, output_dir, canonical_q, preset, referer=referer, timeout=min(timeout, 180))
        if ff_res:
            return ff_res

    return {"ok": False, "error": _trim(last_err or "Download finished but output file was not found.", 180)}


def _send_temp_card(token, channel_id, bot, title, lines, fallback_text):
    from .ascii_ui import send_ascii_animated, strip_emojis
    try:
        send_ascii_animated(token, channel_id, "media", title, lines, extra_text=fallback_text or "", bot=bot)
    except Exception as e:
        print(f"[MEDIA ENGINE] Text send error: {e}")
        if fallback_text:
            try:
                from utils import send_text_to_discord
                send_text_to_discord(token, channel_id, strip_emojis(fallback_text), bot=bot)
            except Exception:
                pass


def start_download_job(bot, token, channel_id, items, media_type, quality, prefix):
    """
    Starts downloading one or more items asynchronously in a background thread.
    Each item is a dict: {'target': url_or_query, 'title': optional_display_title}.
    Immediately returns (lines, card_title, text_msg) acknowledgement for the command caller.
    """
    is_music = media_type == "music"
    label = "MUSIC" if is_music else "VIDEO"
    icon = "[AUDIO]" if is_music else "[VIDEO]"
    canonical_q, preset = get_quality_preset(media_type, quality)
    count = len(items)

    def _notify_media(status=None, active_delta=0, failed_delta=0, last_title=None):
        try:
            import web_server
            web_server.update_media_status(
                status=status,
                active_delta=active_delta,
                failed_delta=failed_delta,
                last_title=last_title,
            )
        except Exception:
            pass

    def _worker():
        succeeded = 0
        failed = 0

        for idx, item in enumerate(items, start=1):
            target = item["target"]
            referer = item.get("referer") or ""
            _notify_media(status="DOWNLOADING", active_delta=1, last_title=_trim(item.get("title") or target, 60))
            try:
                res = download_media(target, media_type=media_type, quality=canonical_q, referer=referer)
            except Exception as e:
                res = {"ok": False, "error": str(e)}

            if not res["ok"]:
                failed += 1
                _notify_media(status="ERROR" if idx == count else None, active_delta=-1, failed_delta=1, last_title=_trim(item.get("title") or target, 60))
                err_lines = [
                    f"Item {idx}/{count}: {_trim(item.get('title') or target, 40)}",
                    "──────────────────────────────────────────",
                    "Status: DOWNLOAD FAILED",
                    f"Reason: {_trim(res['error'], 52)}",
                    f"Source: {detect_source_name(target)}",
                ]
                err_text = (
                    f"[x] **{label.title()} download failed ({idx}/{count})**\n"
                    f"- Target: `{_trim(target, 120)}`\n"
                    f"- Reason: `{res['error']}`"
                )
                _send_temp_card(token, channel_id, bot, f"{label} DOWNLOAD FAILED", err_lines, err_text)
                continue

            succeeded += 1
            record_download_history(media_type, res, channel_id=channel_id)
            _notify_media(status="IDLE", active_delta=-1, last_title=_trim(res["title"], 60))
            uploaded = False
            upload_note = ""
            dl_url = res.get("download_url") or build_media_download_url(media_type, res["filename"])
            upload_path = res["filepath"]
            upload_name = res["filename"]
            temp_fit = None

            if res["size_bytes"] > DISCORD_SAFE_UPLOAD_BYTES and is_music:
                compressed = compress_audio_for_discord(res["filepath"], target_bytes=DISCORD_SAFE_UPLOAD_BYTES)
                if compressed:
                    temp_fit = compressed
                    upload_path = compressed
                    upload_name = os.path.basename(compressed)

            try:
                actual_size_str = format_filesize(os.path.getsize(upload_path))
                if os.path.getsize(upload_path) <= MAX_DISCORD_UPLOAD_BYTES:
                    caption = (
                        f"{icon} **{res['title']}**\n"
                        f"Source: `{res['source']}` | Quality: `{res['quality']}` | "
                        f"Duration: `{res['duration_str']}` | Size: `{actual_size_str}`"
                    )
                    if dl_url.startswith("http"):
                        caption += f"\nDownload: {dl_url}"
                    ok, status_code, err_msg = send_file_to_discord(
                        token, channel_id, upload_path, content=caption, filename=upload_name
                    )
                    if not ok and status_code == 413 and is_music and temp_fit is None:
                        compressed = compress_audio_for_discord(res["filepath"], target_bytes=8_000_000)
                        if compressed:
                            temp_fit = compressed
                            fit_size_str = format_filesize(os.path.getsize(compressed))
                            retry_caption = (
                                f"{icon} **{res['title']}**\n"
                                f"Source: `{res['source']}` | Quality: `{res['quality']}` | "
                                f"Duration: `{res['duration_str']}` | Size: `{fit_size_str}`"
                            )
                            if dl_url.startswith("http"):
                                retry_caption += f"\nDownload: {dl_url}"
                            ok, status_code, err_msg = send_file_to_discord(
                                token, channel_id, compressed, content=retry_caption, filename=os.path.basename(compressed)
                            )
                    if ok:
                        uploaded = True
                    elif status_code == 413:
                        upload_note = "Exceeds Discord server upload limit; use Web Download link."
                    else:
                        upload_note = f"Upload failed (HTTP {status_code}); use Web Download link."
                else:
                    upload_note = f"File ({res['size_str']}) exceeds Discord upload limit; use Web Download link."
            finally:
                if temp_fit and os.path.exists(temp_fit):
                    try:
                        os.remove(temp_fit)
                    except OSError:
                        pass

            if not uploaded:
                done_lines = [
                    f"Title: {_trim(res['title'], 44)}",
                    f"By: {_trim(res['uploader'], 28)} | Source: {res['source']}",
                    f"Duration: {res['duration_str']} | Size: {res['size_str']}",
                    f"Quality: {res['quality'].upper()} ({res['quality_label']})",
                    "──────────────────────────────────────────",
                    f"Saved: {_trim(res['filename'], 46)}",
                    upload_note,
                ]
                done_text = (
                    f"[+] **{label.title()} Downloaded ({idx}/{count})**\n"
                    f"- **Title:** {res['title']}\n"
                    f"- **Source:** `{res['source']}` | **Artist/Channel:** `{res['uploader']}`\n"
                    f"- **Duration:** `{res['duration_str']}` | **Size:** `{res['size_str']}`\n"
                    f"- **Quality:** `{res['quality']}` ({res['quality_label']})\n"
                    + (f"- **Web Download:** {dl_url}\n" if dl_url.startswith("http") else f"- **Saved File:** `downloads/{media_type}/{res['filename']}` (Download in Web Vault Studio)\n")
                    + f"- [i] {upload_note}"
                )
                if res["url"]:
                    done_text += f"\n• **Source Link:** {res['url']}"
                _send_temp_card(token, channel_id, bot, f"{label} DOWNLOADED", done_lines, done_text)

        if count > 1:
            sum_lines = [
                f"Batch Complete: {count} item(s)",
                "──────────────────────────────────────────",
                f"Succeeded: {succeeded}",
                f"Failed: {failed}",
                f"Quality: {canonical_q.upper()} ({preset['label']})",
                f"Folder: downloads/{media_type}/",
            ]
            sum_text = (
                f"[BOX] **{label.title()} batch finished:** "
                f"`{succeeded}` succeeded, `{failed}` failed. "
                f"Saved to `downloads/{media_type}/`."
            )
            _send_temp_card(token, channel_id, bot, f"{label} BATCH COMPLETE", sum_lines, sum_text)

    threading.Thread(target=_worker, daemon=True).start()

    ack_lines = [
        f"Starting {count} {media_type} download(s)...",
        "──────────────────────────────────────────",
        f"Quality: {canonical_q.upper()} ({preset['label']})",
        f"Folder: downloads/{media_type}/",
    ]
    for idx, item in enumerate(items[:5], start=1):
        label_name = item.get("title") or item["target"]
        ack_lines.append(f"  {idx}. {_trim(label_name, 44)}")
    if count > 5:
        ack_lines.append(f"  ... and {count - 5} more")
    ack_lines.append("──────────────────────────────────────────")
    ack_lines.append("Files will upload here if under Discord limit.")

    ack_text = (
        f"{icon} **Downloading {count} {media_type} item(s)** at `{canonical_q}` ({preset['label']})...\n"
        f"Files will be saved in `downloads/{media_type}/` and uploaded here when within Discord's size limit."
    )
    return ack_lines, f"DOWNLOADING {label} ({count})", ack_text
