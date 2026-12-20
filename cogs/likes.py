"""
cogs/likes.py — Plug-and-play Liked Music & Videos Cog for STORM GOD.

Uses a SEPARATE database from saved messages and download history:
  - Supabase table: storm_liked_media
  - Local SQLite fallback: data/liked_media.db

Commands:
  .like <url or query>             Like a song or video
  .like music <url or query>       Like explicitly as music (alias: .mlike)
  .like video <url or query>       Like explicitly as video (alias: .vlike)
  .like last                       Like the most recently downloaded track/video
  .liked [all|music|video] [page]  Browse liked music & videos (aliases: .mliked, .vliked, .favs)
  .liked search <query>            Search liked items
  .liked dl <id>                   Re-download a liked item
  .liked del <id>                  Remove a liked item
  .liked clear confirm             Clear all liked items
"""
import math
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone

import supabase_db
from commands.media_engine import (
    LAST_DOWNLOADED_MEDIA,
    detect_source_name,
    is_url,
    perform_media_search,
    start_download_job,
)
from utils import BASE_DIR

COG = {
    "name": "likes",
    "version": "1.0.0",
    "author": "stormgod",
    "description": "Liked music & videos stored in separate storm_liked_media DB (.like / .liked)",
    "enabled": True,
}

LIKED_DB_PATH = os.path.join(BASE_DIR, "data", "liked_media.db")
_DB_LOCK = threading.RLock()
PER_PAGE = 8

_MUSIC_DOMAIN_HINTS = ("soundcloud.com", "bandcamp.com", "mixcloud.com", "music.youtube.com", "open.spotify.com")


def _get_conn():
    os.makedirs(os.path.dirname(LIKED_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(LIKED_DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS liked_media (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            media_type TEXT NOT NULL DEFAULT 'music',
            title TEXT,
            uploader TEXT,
            source TEXT,
            duration_str TEXT,
            url TEXT,
            note TEXT,
            liked_by TEXT,
            liked_at TEXT
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_liked_type ON liked_media(media_type)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_liked_url ON liked_media(url)")
    conn.commit()
    return conn


def _trim(text, limit):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)] + "..."


def _detect_type(target, explicit=None):
    if explicit in ("music", "video"):
        return explicit
    low = (target or "").lower()
    if any(h in low for h in _MUSIC_DOMAIN_HINTS):
        return "music"
    if any(ext in low for ext in (".mp3", ".flac", ".m4a", ".wav", ".ogg", ".opus")):
        return "music"
    if any(h in low for h in ("tiktok.com", "instagram.com/reel", "vimeo.com", "twitch.tv", ".mp4", ".webm", ".mkv")):
        return "video"
    return "music"


def save_liked_record(record):
    """Returns (record_id, already_liked, backend_name)."""
    if supabase_db.is_enabled():
        ok, sb_id, already = supabase_db.add_liked_media(record)
        if ok and sb_id is not None:
            return sb_id, already, "Supabase"

    with _DB_LOCK:
        conn = _get_conn()
        try:
            url = str(record.get("url") or "").strip()
            if url:
                ex = conn.execute("SELECT id FROM liked_media WHERE url = ? LIMIT 1", (url,)).fetchone()
                if ex:
                    return int(ex["id"]), True, "SQLite DB"
            cur = conn.execute(
                """
                INSERT INTO liked_media (
                    media_type, title, uploader, source, duration_str, url, note, liked_by, liked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["media_type"], record["title"], record["uploader"],
                    record["source"], record["duration_str"], record["url"],
                    record["note"], record["liked_by"], record["liked_at"],
                ),
            )
            conn.commit()
            return int(cur.lastrowid), False, "SQLite DB"
        finally:
            conn.close()


def fetch_liked_rows(media_type=None, limit=PER_PAGE, offset=0):
    if supabase_db.is_enabled():
        ok, total, rows = supabase_db.list_liked_media(media_type=media_type, limit=limit, offset=offset)
        if ok:
            return total, rows

    with _DB_LOCK:
        conn = _get_conn()
        try:
            if media_type in ("music", "video"):
                total = conn.execute("SELECT COUNT(*) AS c FROM liked_media WHERE media_type = ?", (media_type,)).fetchone()["c"]
                rows = [dict(r) for r in conn.execute("SELECT * FROM liked_media WHERE media_type = ? ORDER BY id DESC LIMIT ? OFFSET ?", (media_type, limit, offset)).fetchall()]
            else:
                total = conn.execute("SELECT COUNT(*) AS c FROM liked_media").fetchone()["c"]
                rows = [dict(r) for r in conn.execute("SELECT * FROM liked_media ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()]
            return total, rows
        finally:
            conn.close()


def _fetch_one_liked(rid):
    if supabase_db.is_enabled():
        ok, row = supabase_db.get_liked_media(rid)
        if ok:
            return row
    with _DB_LOCK:
        conn = _get_conn()
        try:
            r = conn.execute("SELECT * FROM liked_media WHERE id = ?", (rid,)).fetchone()
            return dict(r) if r else None
        finally:
            conn.close()


def _like_impl(ctx, explicit_type=None):
    prefix = ctx.prefix
    args = ctx.args

    if len(args) < 2:
        lines = [
            "LIKED MUSIC & VIDEOS",
            "──────────────────────────────────────────",
            f"Like song/video: {prefix}like <url or query>",
            f"Like as music:   {prefix}mlike <url or query>",
            f"Like as video:   {prefix}vlike <url or query>",
            f"Like last DL:    {prefix}like last",
            f"View liked:      {prefix}liked [music | video]",
            f"Download liked:  {prefix}liked dl <id>",
        ]
        return (
            lines,
            "LIKED MEDIA GUIDE",
            f"Usage: `{prefix}like <url or query>`, `{prefix}mlike <query>`, `{prefix}vlike <query>`, or `{prefix}like last`.\nBrowse with `{prefix}liked`.",
        )

    rest = args[1:]
    if not explicit_type and rest[0].lower() in ("music", "video", "audio"):
        explicit_type = "music" if rest[0].lower() in ("music", "audio") else "video"
        rest = rest[1:]
    if not rest:
        return [f"Usage: {prefix}like {explicit_type} <url or query>"], "LIKE USAGE", f"Usage: `{prefix}like {explicit_type} <url or query>`"

    # Shortcut: .like last
    if len(rest) == 1 and rest[0].lower() == "last":
        last = LAST_DOWNLOADED_MEDIA.get(str(ctx.channel_id)) or LAST_DOWNLOADED_MEDIA.get("_global")
        if not last:
            return ["No recent download found to like."], "NO RECENT DOWNLOAD", f"❌ No recent download found. Pass a URL/query instead: `{prefix}like <url or query>`."
        mtype = explicit_type or last.get("media_type") or "music"
        record = {
            "media_type": mtype,
            "title": last.get("title") or "Untitled",
            "uploader": last.get("uploader") or "Unknown",
            "source": last.get("source") or "Web",
            "duration_str": last.get("duration_str") or "N/A",
            "url": last.get("url") or "",
            "note": "",
            "liked_by": str(ctx.author_name or ""),
            "liked_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        }
    else:
        raw_target = " ".join(rest).strip()
        mtype = _detect_type(raw_target, explicit=explicit_type)
        title = raw_target
        uploader = "Unknown"
        duration_str = "N/A"
        source = detect_source_name(raw_target)
        final_url = raw_target

        # Resolve metadata for URL or query via yt-dlp search
        if not is_url(raw_target):
            results, _, src_label = perform_media_search(raw_target, max_results=1)
            if results:
                hit = results[0]
                title = hit["title"]
                uploader = hit["uploader"]
                duration_str = hit["duration_str"]
                source = hit["source"] or src_label
                final_url = hit["url"]
        else:
            results, _, _ = perform_media_search(raw_target, max_results=1)
            if results:
                hit = results[0]
                title = hit["title"] or raw_target
                uploader = hit["uploader"] or "Unknown"
                duration_str = hit["duration_str"] or "N/A"
                source = hit["source"] or source
                final_url = hit["url"] or raw_target

        record = {
            "media_type": mtype,
            "title": title,
            "uploader": uploader,
            "source": source,
            "duration_str": duration_str,
            "url": final_url,
            "note": "",
            "liked_by": str(ctx.author_name or ""),
            "liked_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        }

    rid, already, backend = save_liked_record(record)
    tag = "MUSIC" if record["media_type"] == "music" else "VIDEO"
    icon = "🎵" if record["media_type"] == "music" else "🎬"
    if already:
        return (
            [f"Already liked as #{rid} ({tag}).", f"Title: {_trim(record['title'], 44)}", f"View: {prefix}liked"],
            f"ALREADY LIKED (#{rid})",
            f"ℹ️ Already in your liked {record['media_type']} list as **#{rid}** (`{record['title']}`).",
        )

    lines = [
        f"Liked #{rid} [{tag}] ({backend})",
        "──────────────────────────────────────────",
        f"Title: {_trim(record['title'], 44)}",
        f"By: {_trim(record['uploader'], 28)} | Dur: {record['duration_str']}",
        f"Source: {record['source']}",
        "──────────────────────────────────────────",
        f"List: {prefix}liked | Download: {prefix}liked dl {rid}",
    ]
    text_msg = (
        f"❤️ **Liked {tag} `#{rid}`** ({backend})\n"
        f"• {icon} **[{record['title']}]({record['url']})**\n"
        f"• By `{record['uploader']}` | `{record['duration_str']}` | `{record['source']}`\n"
        f"Re-download anytime: `{prefix}liked dl {rid}`"
    )
    return lines, f"LIKED {tag} (#{rid})", text_msg


def handle_like(ctx):
    return _like_impl(ctx, explicit_type=None)


def handle_mlike(ctx):
    return _like_impl(ctx, explicit_type="music")


def handle_vlike(ctx):
    return _like_impl(ctx, explicit_type="video")


def _format_liked_list(rows, total, page, prefix, filter_label="ALL"):
    total_pages = max(1, math.ceil(total / PER_PAGE))
    page = max(1, min(page, total_pages))

    lines = [
        f"Filter: {filter_label} | Total: {total} | Page {page}/{total_pages}",
        "──────────────────────────────────────────",
    ]
    text_lines = [f"❤️ **[ LIKED MEDIA — {filter_label} ({total} total, Page {page}/{total_pages}) ]**\n"]

    for row in rows:
        mtype = (row.get("media_type") or "music").upper()
        icon = "🎵" if mtype == "MUSIC" else "🎬"
        title = _trim(row.get("title") or row.get("url") or "Untitled", 40)
        dur = row.get("duration_str") or "N/A"
        src = row.get("source") or "Web"
        lines.append(f"#{row['id']:<3} [{mtype[:3]}] {title}")
        lines.append(f"     {src} | {dur}")
        text_lines.append(f"**#{row['id']}** {icon} [{row.get('title') or 'Untitled'}]({row.get('url') or ''}) — `{src}` | `{dur}`")

    lines.append("──────────────────────────────────────────")
    lines.append(f"DL: {prefix}liked dl <id> | Del: {prefix}liked del <id>")
    lines.append(f"Filter: {prefix}liked music | {prefix}liked video")
    text_lines.append(f"\nDownload: `{prefix}liked dl <id>` | Remove: `{prefix}liked del <id>` | Search: `{prefix}liked search <query>`")
    return lines, f"LIKED MEDIA ({page}/{total_pages})", "\n".join(text_lines)


def _liked_impl(ctx, forced_type=None):
    prefix = ctx.prefix
    args = ctx.args
    sub = args[1].lower() if len(args) > 1 else "all"

    if sub == "clear":
        if len(args) >= 3 and args[2].lower() == "confirm":
            deleted = None
            if supabase_db.is_enabled():
                ok, cnt = supabase_db.clear_liked_media()
                if ok:
                    deleted = cnt
            if deleted is None:
                with _DB_LOCK:
                    conn = _get_conn()
                    try:
                        cur = conn.execute("DELETE FROM liked_media")
                        conn.commit()
                        deleted = cur.rowcount
                    finally:
                        conn.close()
            return [f"Cleared {deleted} liked item(s)."], "LIKED CLEARED", f"🗑️ Cleared **{deleted}** liked item(s)."
        return [f"Confirm with: {prefix}liked clear confirm"], "CONFIRM CLEAR", f"⚠️ Confirm with `{prefix}liked clear confirm`."

    if sub in ("del", "delete", "rm", "remove", "unlike"):
        if len(args) < 3 or not args[2].isdigit():
            return [f"Usage: {prefix}liked del <id>"], "LIKED DELETE", f"Usage: `{prefix}liked del <id>`"
        rid = int(args[2])
        deleted = None
        if supabase_db.is_enabled():
            ok, cnt = supabase_db.delete_liked_media(rid)
            if ok:
                deleted = cnt
        if deleted is None:
            with _DB_LOCK:
                conn = _get_conn()
                try:
                    cur = conn.execute("DELETE FROM liked_media WHERE id = ?", (rid,))
                    conn.commit()
                    deleted = cur.rowcount
                finally:
                    conn.close()
        if deleted:
            return [f"Removed liked item #{rid}."], "UNLIKED", f"🗑️ Removed liked item **#{rid}**."
        return [f"Liked item #{rid} not found."], "NOT FOUND", f"❌ Liked item **#{rid}** not found."

    if sub in ("dl", "download"):
        if len(args) < 3 or not args[2].isdigit():
            return [f"Usage: {prefix}liked dl <id>"], "LIKED DOWNLOAD", f"Usage: `{prefix}liked dl <id>`"
        rid = int(args[2])
        row = _fetch_one_liked(rid)
        if not row:
            return [f"Liked item #{rid} not found."], "NOT FOUND", f"❌ Liked item **#{rid}** not found."
        mtype = row.get("media_type") if row.get("media_type") in ("music", "video") else "music"
        quality = ctx.state.get("music_quality", "high") if mtype == "music" else ctx.state.get("video_quality", "1080p")
        return start_download_job(
            bot=ctx.bot,
            token=ctx.token,
            channel_id=ctx.channel_id,
            items=[{"target": row.get("url") or row.get("title"), "title": row.get("title") or ""}],
            media_type=mtype,
            quality=quality,
            prefix=prefix,
        )

    if sub == "search":
        q = " ".join(args[2:]).strip()
        if not q:
            return [f"Usage: {prefix}liked search <query>"], "LIKED SEARCH", f"Usage: `{prefix}liked search <query>`"
        rows = None
        total = 0
        if supabase_db.is_enabled():
            ok, sb_t, sb_r = supabase_db.search_liked_media(q, limit=PER_PAGE)
            if ok:
                total, rows = sb_t, sb_r
        if rows is None:
            like = f"%{q}%"
            with _DB_LOCK:
                conn = _get_conn()
                try:
                    total = conn.execute("SELECT COUNT(*) AS c FROM liked_media WHERE title LIKE ? OR uploader LIKE ? OR source LIKE ? OR note LIKE ?", (like, like, like, like)).fetchone()["c"]
                    rows = [dict(r) for r in conn.execute("SELECT * FROM liked_media WHERE title LIKE ? OR uploader LIKE ? OR source LIKE ? OR note LIKE ? ORDER BY id DESC LIMIT ?", (like, like, like, like, PER_PAGE)).fetchall()]
                finally:
                    conn.close()
        if not rows:
            return [f"No liked items match '{q}'."], "LIKED SEARCH", f"No liked items matching `{q}`."
        return _format_liked_list(rows, total, 1, prefix, filter_label=f"SEARCH: {_trim(q, 18)}")

    # Filter & page
    mtype = forced_type
    page = 1
    if sub in ("music", "audio"):
        mtype = "music"
        if len(args) >= 3 and args[2].isdigit():
            page = max(1, int(args[2]))
    elif sub == "video":
        mtype = "video"
        if len(args) >= 3 and args[2].isdigit():
            page = max(1, int(args[2]))
    elif sub.isdigit():
        page = max(1, int(sub))
    elif sub == "all" and len(args) >= 3 and args[2].isdigit():
        page = max(1, int(args[2]))

    total, rows = fetch_liked_rows(media_type=mtype, limit=PER_PAGE, offset=(page - 1) * PER_PAGE)
    if total == 0:
        return (
            ["No liked music or videos yet.", f"Add one: {prefix}like <url or query>", f"Or after downloading: {prefix}like last"],
            "LIKED MEDIA",
            f"No liked media yet! Try `{prefix}like <url or query>` or `{prefix}like last`.",
        )

    filter_label = (mtype or "all").upper()
    return _format_liked_list(rows, total, page, prefix, filter_label=filter_label)


def handle_liked(ctx):
    return _liked_impl(ctx, forced_type=None)


def handle_mliked(ctx):
    return _liked_impl(ctx, forced_type="music")


def handle_vliked(ctx):
    return _liked_impl(ctx, forced_type="video")


def setup(registry):
    registry.register_command(
        "like",
        handle_like,
        desc="Like a song or video (stored in separate storm_liked_media DB).",
        usage=".like [music|video] <url or query> | .like last",
    )
    registry.register_command(
        "mlike",
        handle_mlike,
        desc="Like a music track.",
        usage=".mlike <url or query>",
    )
    registry.register_command(
        "vlike",
        handle_vlike,
        desc="Like a video.",
        usage=".vlike <url or query>",
    )
    registry.register_command(
        "liked",
        handle_liked,
        aliases=["favs", "favorites"],
        desc="Browse, search, download, or delete liked music & videos.",
        usage=".liked [all|music|video|search <q>|dl <id>|del <id>]",
    )
    registry.register_command(
        "mliked",
        handle_mliked,
        desc="List liked music tracks.",
        usage=".mliked [page]",
    )
    registry.register_command(
        "vliked",
        handle_vliked,
        desc="List liked videos.",
        usage=".vliked [page]",
    )
