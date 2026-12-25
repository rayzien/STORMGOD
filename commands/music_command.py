"""
commands/music_command.py — YouTube Music Engine & Quality Selector using yt-dlp (Text-Based Commands)
"""
import os
import time
import math
import re
import subprocess
import json

from .media_engine import (
    DEFAULT_PER_PAGE,
    DEFAULT_SEARCH_COUNT,
    MUSIC_QUALITY_PRESETS,
    SUPPORTED_SITES_SUMMARY,
    format_duration,
    format_search_page,
    format_views,
    get_quality_preset,
    get_search_session,
    handle_quality_command,
    parse_selection_tokens,
    perform_media_search,
    save_search_session,
    start_download_job,
)

# Per-user last music search cache (kept for compatibility; synced with media_engine)
LAST_MUSIC_SEARCH = {}

# Per-channel music queue: channel_id -> {'queue': [], 'current': None, 'status': 'idle'}
MUSIC_QUEUE = {}

# Backwards-compatible mapping including new 'highest' and 'flac' presets
QUALITY_SETTINGS = {
    "highest": {"label": "Highest (320 kbps MP3)", "format": "bestaudio/best", "bitrate": "320k"},
    "best": {"label": "Best / Lossless (320kbps)", "format": "bestaudio/best", "bitrate": "320k"},
    "320k": {"label": "320 kbps (Ultra High)", "format": "bestaudio/best", "bitrate": "320k"},
    "flac": {"label": "Lossless (FLAC)", "format": "bestaudio/best", "bitrate": "lossless"},
    "high": {"label": "High Quality (192kbps)", "format": "bestaudio[ext=m4a]/bestaudio/best", "bitrate": "192k"},
    "192k": {"label": "192 kbps (Standard High)", "format": "bestaudio/best", "bitrate": "192k"},
    "medium": {"label": "Medium Quality (128kbps)", "format": "bestaudio[abr<=160]/bestaudio/best", "bitrate": "128k"},
    "128k": {"label": "128 kbps (Standard)", "format": "bestaudio[abr<=160]/bestaudio/best", "bitrate": "128k"},
    "low": {"label": "Low Quality / Data Saver (64kbps)", "format": "worstaudio/bestaudio[abr<=96]/best", "bitrate": "64k"},
    "64k": {"label": "64 kbps (Low)", "format": "worstaudio/bestaudio[abr<=96]/best", "bitrate": "64k"},
}

def perform_yt_music_search(query, max_results=10):
    """
    Searches YouTube music tracks using yt-dlp.
    Returns list of track dicts: [{'title', 'uploader', 'duration', 'views', 'url', 'id'}]
    """
    results = []
    query_str = query.strip()
    search_term = query_str if query_str.startswith("http://") or query_str.startswith("https://") else f"ytsearch{max_results}:{query_str}"

    # Try importing yt_dlp library first
    try:
        import yt_dlp
        ydl_opts = {
            'extract_flat': True,
            'quiet': True,
            'skip_download': True,
            'no_warnings': True,
            'default_search': 'ytsearch'
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(search_term, download=False)
            if info:
                entries = info.get('entries', [info]) if 'entries' in info else [info]
                for entry in entries:
                    if not entry:
                        continue
                    video_id = entry.get('id', '')
                    title = entry.get('title', 'Unknown Track')
                    uploader = entry.get('uploader') or entry.get('channel') or 'Unknown Artist'
                    duration = entry.get('duration')
                    views = entry.get('view_count')
                    url = entry.get('webpage_url') or f"https://www.youtube.com/watch?v={video_id}"
                    results.append({
                        'id': video_id,
                        'title': title,
                        'uploader': uploader,
                        'duration': duration,
                        'duration_str': format_duration(duration),
                        'views': views,
                        'views_str': format_views(views),
                        'url': url
                    })
                if results:
                    return results
    except Exception as e:
        print(f"[MUSIC ENGINE] yt_dlp module search fallback: {e}")

    # Fallback to calling yt-dlp CLI via subprocess
    try:
        cmd = [
            "yt-dlp",
            "--dump-single-json",
            "--flat-playlist",
            "--default-search", "ytsearch",
            search_term
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if proc.returncode == 0 and proc.stdout:
            data = json.loads(proc.stdout)
            entries = data.get('entries', [data]) if 'entries' in data else [data]
            for entry in entries:
                if not entry:
                    continue
                video_id = entry.get('id', '')
                title = entry.get('title', 'Unknown Track')
                uploader = entry.get('uploader') or entry.get('channel') or 'Unknown Artist'
                duration = entry.get('duration')
                views = entry.get('view_count')
                url = entry.get('webpage_url') or f"https://www.youtube.com/watch?v={video_id}"
                results.append({
                    'id': video_id,
                    'title': title,
                    'uploader': uploader,
                    'duration': duration,
                    'duration_str': format_duration(duration),
                    'views': views,
                    'views_str': format_views(views),
                    'url': url
                })
    except Exception as e:
        print(f"[MUSIC ENGINE] yt-dlp CLI search exception: {e}")

    return results

def extract_audio_info(url_or_query, quality="high"):
    """
    Extracts deep track metadata and direct audio format URLs using yt-dlp,
    respecting source prefixes (sc:, yt:, etc.) with SoundCloud fallback on plain text queries.
    """
    from .media_engine import _build_ydl_base_opts, _has_explicit_search_prefix, is_url, resolve_search_target

    qual_config = QUALITY_SETTINGS.get(quality.lower(), QUALITY_SETTINGS["high"])
    fmt = qual_config["format"]
    raw_query = (url_or_query or "").strip()
    if not raw_query:
        return None

    search_target, clean_query, _ = resolve_search_target(raw_query, max_results=1)
    has_explicit_prefix = _has_explicit_search_prefix(raw_query)
    candidates = [search_target]
    if not is_url(raw_query) and not has_explicit_prefix and clean_query:
        candidates.append(f"scsearch1:{clean_query}")

    def _pack_info(info):
        if "entries" in info and info["entries"]:
            info = info["entries"][0]
        if not info or not isinstance(info, dict):
            return None
        audio_url = info.get("url") or ""
        if not audio_url and isinstance(info.get("formats"), list):
            for fobj in reversed(info["formats"]):
                if fobj.get("url") and fobj.get("acodec") not in (None, "none"):
                    audio_url = fobj["url"]
                    break
        title = info.get("title", "Unknown Track")
        uploader = info.get("uploader") or info.get("channel") or "Unknown"
        duration = info.get("duration")
        views = info.get("view_count")
        webpage = info.get("webpage_url") or (
            f"https://www.youtube.com/watch?v={info.get('id', '')}" if info.get("id") else ""
        )
        abr = info.get("abr") or qual_config["bitrate"]
        acodec = info.get("acodec") or "aac/opus"
        ext = info.get("ext") or "m4a"
        return {
            "id": info.get("id", ""),
            "title": title,
            "uploader": uploader,
            "duration": duration,
            "duration_str": format_duration(duration),
            "views": views,
            "views_str": format_views(views),
            "url": webpage,
            "audio_url": audio_url,
            "quality": quality,
            "quality_label": qual_config["label"],
            "bitrate": f"{abr}kbps" if isinstance(abr, (int, float)) else str(abr),
            "acodec": acodec,
            "ext": ext,
        }

    try:
        import yt_dlp
        has_ytdlp_mod = True
    except ImportError:
        has_ytdlp_mod = False

    if has_ytdlp_mod:
        for target_spec in candidates:
            try:
                ydl_opts = _build_ydl_base_opts(target_spec)
                ydl_opts.update({"format": fmt, "skip_download": True})
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(target_spec, download=False)
                    packed = _pack_info(info) if info else None
                    if packed and (packed["audio_url"] or packed["url"]):
                        return packed
            except Exception as e:
                print(f"[MUSIC ENGINE] extract_audio_info module fallback ({target_spec}): {e}")

    # Fallback via subprocess CLI when Python module is absent or unsuccessful
    for target_spec in candidates:
        try:
            cmd = [
                "yt-dlp",
                "--no-warnings",
                "--no-playlist",
                "--extractor-args", "youtube:player_client=android_vr,android,web,tv",
                "-j",
                "-f", fmt,
                target_spec,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            if proc.returncode == 0 and proc.stdout:
                info = json.loads(proc.stdout.splitlines()[0])
                packed = _pack_info(info) if info else None
                if packed and (packed["audio_url"] or packed["url"]):
                    return packed
        except Exception as e:
            print(f"[MUSIC ENGINE] extract_audio_info subprocess error ({target_spec}): {e}")

    return None

# --- Text Command Handlers ---

def handle_music_download(bot, token, channel_id, args, state, author_id):
    """
    Text Command: .mdl <url or song query>
    Direct downloads music from YouTube or any yt-dlp supported site using active music quality.
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "MUSIC DIRECT DOWNLOADER",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}mdl <url or song name>",
            "Examples:",
            f"  {prefix}mdl https://youtu.be/dQw4w9WgXcQ",
            f"  {prefix}mdl https://soundcloud.com/artist/track",
            f"  {prefix}mdl lofi hip hop beats",
            "──────────────────────────────────────────",
            f"Search: {prefix}msearch <query> | Quality: {prefix}mq show",
            "Sites: YouTube, SoundCloud, Bandcamp, TikTok, X, etc.",
        ]
        text_msg = (
            f"🎵 **[ MUSIC DIRECT DOWNLOADER ]**\n"
            f"• Usage: `{prefix}mdl <url or song query>`\n"
            f"• Supported: {SUPPORTED_SITES_SUMMARY}\n"
            f"• Search first: `{prefix}msearch <query>`\n"
            f"• Quality: `{prefix}mq show` | `{prefix}mq set highest`"
        )
        return lines, "MUSIC DOWNLOADER GUIDE", text_msg

    target = " ".join(args[1:]).strip()
    quality = state.get("music_quality", "high")
    return start_download_job(
        bot=bot,
        token=token,
        channel_id=channel_id,
        items=[{"target": target, "title": target}],
        media_type="music",
        quality=quality,
        prefix=prefix,
    )


def handle_music_search(bot, token, channel_id, args, state, author_id):
    """
    Text Command: .msearch <query>
    Real-time multi-source music search returning paginated 1, 2, 3, 4... results.
    Supports site prefixes: sc:<query>, yt:<query>, bil:<query>, dm:<query>, or playlist URLs.
    """
    prefix = state.get("prefix", ".")
    query = " ".join(args[1:]).strip() if len(args) > 1 else ""

    if not query:
        lines = [
            "YT-DLP MUSIC SEARCH ENGINE",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}msearch <song / artist query>",
            f"Pages:  {prefix}ms n (next) | {prefix}ms p / {prefix}mn p (prev)",
            f"Select: {prefix}ms 1  OR  {prefix}ms 1 2 3 4  OR  1-4",
            f"Direct: {prefix}mdl <url>",
            "Site Prefixes: yt:  sc:  bil:  dm:  (or playlist URL)",
            "──────────────────────────────────────────",
            f"Quality: {prefix}mq show | {prefix}mq set highest",
        ]
        text_msg = (
            f"🎵 **[ MUSIC SEARCH ENGINE ]**\n"
            f"• `{prefix}msearch <query>` — Search YouTube (or `sc:<query>` for SoundCloud)\n"
            f"• `{prefix}ms n` / `{prefix}ms p` (or `{prefix}mn p`) — Next / Previous page\n"
            f"• `{prefix}ms 1` or `{prefix}ms 1 2 3 4` or `{prefix}ms 1-4` — Download track(s)\n"
            f"• `{prefix}mdl <url>` — Direct download from {SUPPORTED_SITES_SUMMARY}\n"
            f"• `{prefix}mq show` / `{prefix}mq set highest` — Manage audio quality"
        )
        return lines, "MUSIC SEARCH GUIDE", text_msg

    results, clean_query, source_label = perform_media_search(query, max_results=DEFAULT_SEARCH_COUNT)
    if not results:
        lines = [
            f"Music Search: \"{clean_query[:28]}\"",
            f"Source: {source_label}",
            "──────────────────────────────────────────",
            "Status: NO MUSIC RESULTS FOUND",
            "Try another query or prefix (e.g. sc:<query>).",
        ]
        text_msg = f"❌ No music found on `{source_label}` for `{clean_query}`."
        return lines, "MUSIC SEARCH FAILED", text_msg

    LAST_MUSIC_SEARCH[(channel_id, author_id)] = results
    session = save_search_session(
        media_type="music",
        channel_id=channel_id,
        author_id=author_id,
        query=clean_query,
        source=source_label,
        results=results,
        per_page=DEFAULT_PER_PAGE,
    )
    return format_search_page(session, prefix, media_type="music")


def handle_music_select(bot, token, channel_id, args, state, author_id):
    """
    Text Commands:
      .ms n / .ms next                  -> next page
      .ms p / .ms prev / .mn p          -> previous page
      .ms page <num>                    -> jump to page
      .ms <1> [2 3 4 ...] / <1-4>       -> download one or multiple tracks from last search
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "MUSIC SELECT & PAGINATION",
            "──────────────────────────────────────────",
            f"Next Page: {prefix}ms n",
            f"Prev Page: {prefix}ms p  (or {prefix}mn p)",
            f"Download:  {prefix}ms 1  |  {prefix}ms 1 2 3 4  |  {prefix}ms 1-4",
            "──────────────────────────────────────────",
            f"Run {prefix}msearch <query> first to load results.",
        ]
        text_msg = (
            f"Usage:\n"
            f"• `{prefix}ms n` / `{prefix}ms p` (or `{prefix}mn p`) — Turn pages\n"
            f"• `{prefix}ms 1` or `{prefix}ms 1 2 3 4` or `{prefix}ms 1-4` — Download track(s)"
        )
        return lines, "MUSIC SELECT GUIDE", text_msg

    session = get_search_session("music", channel_id, author_id)
    if not session or not session.get("results"):
        lines = [
            "MUSIC SELECT EXPIRED",
            "──────────────────────────────────────────",
            "No active music search session found.",
            f"Run {prefix}msearch <query> first.",
        ]
        text_msg = f"❌ No active music search session. Run `{prefix}msearch <query>` first."
        return lines, "NO SEARCH SESSION", text_msg

    results = session["results"]
    total_pages = max(1, math.ceil(len(results) / session.get("per_page", DEFAULT_PER_PAGE)))
    sub = args[1].lower()

    # Pagination: next
    if sub in ("n", "next", ">"):
        if session["page"] >= total_pages:
            lines = [
                f"Already on last page ({session['page']}/{total_pages}).",
                f"Use {prefix}ms p or {prefix}mn p to go back.",
                f"Or download: {prefix}ms 1 2 3",
            ]
            return lines, "LAST PAGE", f"ℹ️ Already on the last page (**{session['page']}/{total_pages}**)."
        session["page"] += 1
        return format_search_page(session, prefix, media_type="music")

    # Pagination: previous
    if sub in ("p", "prev", "previous", "<", "back"):
        if session["page"] <= 1:
            lines = [
                f"Already on first page (1/{total_pages}).",
                f"Use {prefix}ms n to go forward.",
                f"Or download: {prefix}ms 1 2 3",
            ]
            return lines, "FIRST PAGE", f"ℹ️ Already on the first page (**1/{total_pages}**)."
        session["page"] -= 1
        return format_search_page(session, prefix, media_type="music")

    # Pagination: jump to explicit page
    if sub == "page" and len(args) >= 3 and args[2].isdigit():
        target_page = max(1, min(int(args[2]), total_pages))
        session["page"] = target_page
        return format_search_page(session, prefix, media_type="music")

    # Download one or multiple items: .ms 1 | .ms 1 2 3 4 | .ms 1,2,3 | .ms 1-4
    indices, invalid = parse_selection_tokens(args[1:], len(results))
    if not indices:
        lines = [
            "INVALID TRACK SELECTION",
            "──────────────────────────────────────────",
            f"Invalid input: {' '.join(args[1:])[:36]}",
            f"Valid track range: 1 to {len(results)}",
            f"Examples: {prefix}ms 1 | {prefix}ms 1 2 3 4 | {prefix}ms 1-4",
            f"Pages: {prefix}ms n | {prefix}ms p / {prefix}mn p",
        ]
        text_msg = (
            f"⚠️ Invalid selection `{' '.join(args[1:])}`. Choose numbers `1-{len(results)}` "
            f"(e.g. `{prefix}ms 1`, `{prefix}ms 1 2 3 4`, or `{prefix}ms 1-4`)."
        )
        return lines, "INVALID SELECTION", text_msg

    items = [{"target": results[i]["url"], "title": results[i]["title"]} for i in indices]
    quality = state.get("music_quality", "high")
    ack_lines, ack_title, ack_text = start_download_job(
        bot=bot,
        token=token,
        channel_id=channel_id,
        items=items,
        media_type="music",
        quality=quality,
        prefix=prefix,
    )
    if invalid:
        note = f"Skipped out-of-range: {', '.join(invalid[:8])}"
        ack_lines.append(note)
        ack_text += f"\n⚠️ {note}"
    return ack_lines, ack_title, ack_text

def handle_music_play(bot, token, channel_id, args, state, author_id, guild_id=None):
    """
    Text Command: .mplay <query or URL> / .play <query or URL>
    Fetches track info via yt-dlp, applies quality setting, and adds to queue.
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "MUSIC PLAYER ENGINE",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}mplay <song name or YouTube URL>",
            "Examples:",
            f"  {prefix}mplay lofi hip hop beats",
            f"  {prefix}mplay https://youtu.be/dQw4w9WgXcQ",
            "──────────────────────────────────────────",
            f"Quality: {state.get('music_quality', 'high').upper()}"
        ]
        text_msg = (
            f"**[ MUSIC PLAYER ENGINE ]**\n"
            f"Syntax: `{prefix}mplay <song name or YouTube URL>`\n"
            f"Example: `{prefix}mplay faded alan walker` or `{prefix}play <link>`\n"
            f"Current Audio Quality: `{state.get('music_quality', 'high')}`"
        )
        return lines, "MUSIC PLAYER GUIDE", text_msg

    query = " ".join(args[1:]).strip()
    quality = state.get("music_quality", "high")

    track_info = extract_audio_info(query, quality=quality)
    if not track_info:
        lines = [
            f"Music Play: \"{query[:25]}\"",
            "──────────────────────────────────────────",
            "Status: FAILED TO EXTRACT AUDIO",
            "Verify URL or search terms and try again."
        ]
        text_msg = f"❌ Failed to extract audio for `{query}` using yt-dlp. Please check the song name or URL."
        return lines, "AUDIO EXTRACTION FAILED", text_msg

    # Manage Queue
    if channel_id not in MUSIC_QUEUE:
        MUSIC_QUEUE[channel_id] = {'queue': [], 'current': None, 'status': 'playing'}

    q_data = MUSIC_QUEUE[channel_id]
    q_data['queue'].append(track_info)

    pos = len(q_data['queue'])
    is_now_playing = (pos == 1 and q_data['current'] is None)

    if is_now_playing:
        q_data['current'] = q_data['queue'].pop(0)
        q_data['status'] = 'playing'

    current_track = q_data['current'] if is_now_playing else track_info

    lines = [
        f"🎵 {'NOW PLAYING' if is_now_playing else 'ADDED TO QUEUE'}",
        "──────────────────────────────────────────",
        f"Title: {current_track['title'][:35]}",
        f"Artist: {current_track['uploader'][:25]}",
        f"Duration: {current_track['duration_str']} | Bitrate: {current_track['bitrate']}",
        f"Quality: {current_track['quality_label']}",
        "──────────────────────────────────────────",
        f"Queue Pos: {'Now Playing (#1)' if is_now_playing else f'Position #{pos}'}"
    ]

    text_lines = [
        f"🎵 **[{'NOW PLAYING' if is_now_playing else 'ADDED TO QUEUE'}]**",
        f"**Track:** [{current_track['title']}]({current_track['url']})",
        f"> 👤 **Artist:** `{current_track['uploader']}`",
        f"> ⏱️ **Duration:** `{current_track['duration_str']}` | 👁️ **Views:** `{current_track['views_str']}`",
        f"> 🎚️ **Audio Quality:** `{current_track['quality_label']}` (`{current_track['bitrate']}`)",
        f"> 📁 **Codec/Format:** `{current_track['acodec']}` / `.{current_track['ext']}`",
    ]

    if current_track.get('audio_url'):
        text_lines.append(f"> 🔗 **Direct Stream URL:** [Click to Listen/Download Stream]({current_track['audio_url']})")

    if not is_now_playing:
        text_lines.append(f"\n📌 Queue Position: **#{pos}** | Use `{prefix}mqueue` to view the playlist.")
    else:
        text_lines.append(f"\n▶️ Track ready. Type `{prefix}mstop` to stop or `{prefix}mqueue` for queue.")

    try:
        from .voice_engine import VOICE_MANAGER
        active_sessions = VOICE_MANAGER.status(token)
        same_guild_active = any(
            s.get("connected") and (not guild_id or str(s.get("guild_id")) == str(guild_id))
            for s in active_sessions
        )
        in_vc = VOICE_MANAGER.find_user_voice_channel(token, user_id=author_id, guild_id=guild_id)
        if same_guild_active or in_vc:
            vc_play = VOICE_MANAGER.play_in_vc(
                token, query, guild_id=guild_id, user_id=author_id, quality=quality, track_info=track_info
            )
            if vc_play.get("ok"):
                text_lines.append(f"> [VC] Streaming in VC: <#{vc_play['channel_id']}> (DAVE v{vc_play['dave_version']})")
    except Exception:
        pass

    text_msg = "\n".join(text_lines)
    card_title = f"{'PLAYING' if is_now_playing else 'QUEUED'}: {current_track['title'][:20].upper()}"

    return lines, card_title, text_msg

def handle_music_quality(bot, token, channel_id, args, state, update_state_func):
    """
    Text Command: .mq [show | set <preset>]  (alias: .mquality)
    Shows all audio quality presets + default, or sets active music quality.
    """
    return handle_quality_command("music", args, state, update_state_func)

def handle_music_info(bot, token, channel_id, args, state):
    """
    Text Command: .minfo <query or URL>
    Fetches detailed technical audio specs and qualities for a YouTube track using yt-dlp.
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "TRACK MEDIA INFO EXAMINER",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}minfo <song name or URL>",
            "Example:",
            f"  {prefix}minfo https://youtu.be/dQw4w9WgXcQ",
            "──────────────────────────────────────────",
            "Shows exact codecs, bitrates & audio formats."
        ]
        text_msg = f"ℹ️ Please provide a song name or URL. Usage: `{prefix}minfo <query or URL>`"
        return lines, "MEDIA INFO GUIDE", text_msg

    query = " ".join(args[1:]).strip()
    quality = state.get("music_quality", "high")
    info = extract_audio_info(query, quality=quality)

    if not info:
        lines = [
            f"Media Info: \"{query[:25]}\"",
            "──────────────────────────────────────────",
            "Status: UNABLE TO INSPECT MEDIA",
            "Verify URL or query terms."
        ]
        text_msg = f"❌ Unable to retrieve media details for `{query}`."
        return lines, "MEDIA INSPECTION FAILED", text_msg

    lines = [
        f"TRACK INFO: {info['title'][:30]}",
        "──────────────────────────────────────────",
        f"Artist: {info['uploader'][:25]}",
        f"Duration: {info['duration_str']} | Views: {info['views_str']}",
        f"Codec: {info['acodec']} | Ext: .{info['ext']}",
        f"Bitrate: {info['bitrate']} | Profile: {info['quality_label']}",
        "──────────────────────────────────────────",
        f"URL: {info['url'][:40]}"
    ]

    text_msg = (
        f"🔍 **[ MEDIA TRACK TECHNICAL DETAILS ]**\n"
        f"• **Title:** [{info['title']}]({info['url']})\n"
        f"• **Artist/Channel:** `{info['uploader']}`\n"
        f"• **Duration:** `{info['duration_str']}`\n"
        f"• **View Count:** `{info['views_str']}`\n"
        f"• **Audio Codec:** `{info['acodec']}`\n"
        f"• **Audio Extension:** `.{info['ext']}`\n"
        f"• **Extracted Bitrate:** `{info['bitrate']}`\n"
        f"• **Active Profile:** `{info['quality_label']}`\n"
        f"• 🔗 **Direct Stream URL:** [Audio Link]({info['audio_url']})"
    )

    return lines, f"MEDIA INFO: {info['title'][:20].upper()}", text_msg

def handle_music_queue(bot, token, channel_id, args, state):
    """
    Text Command: .mqueue / .queue
    Displays the active music queue for the current channel.
    """
    prefix = state.get("prefix", ".")
    q_data = MUSIC_QUEUE.get(channel_id, {'queue': [], 'current': None, 'status': 'idle'})

    current = q_data.get('current')
    queue_list = q_data.get('queue', [])

    if not current and not queue_list:
        lines = [
            "MUSIC QUEUE — CHANNEL PLAYLIST",
            "──────────────────────────────────────────",
            "Status: QUEUE IS CURRENTLY EMPTY",
            f"Add music: {prefix}mplay <song name or url>",
            f"Search music: {prefix}msearch <query>"
        ]
        text_msg = f"🎵 **[ MUSIC QUEUE ]**\nThe music queue is currently empty.\nUse `{prefix}mplay <song name>` or `{prefix}msearch <query>` to add tracks!"
        return lines, "MUSIC QUEUE EMPTY", text_msg

    lines = [
        "MUSIC QUEUE — CHANNEL PLAYLIST",
        "──────────────────────────────────────────"
    ]

    if current:
        lines.append(f"▶ NOW PLAYING: {current['title'][:32]}")
        lines.append(f"  Artist: {current['uploader'][:20]} | Dur: {current['duration_str']}")
        lines.append("──────────────────────────────────────────")

    if queue_list:
        lines.append(f"UP NEXT ({len(queue_list)} track(s)):")
        for idx, track in enumerate(queue_list[:5], start=1):
            lines.append(f"{idx}. {track['title'][:35]} ({track['duration_str']})")
        if len(queue_list) > 5:
            lines.append(f"... and {len(queue_list) - 5} more tracks.")
    else:
        lines.append("Up Next: No remaining queued tracks.")

    lines.append("──────────────────────────────────────────")
    lines.append(f"Stop: {prefix}mstop | Skip: {prefix}skip")

    text_lines = [
        f"🎶 **[ MUSIC QUEUE & PLAYLIST ]**\n"
    ]
    if current:
        text_lines.append(
            f"▶️ **Now Playing:** [{current['title']}]({current['url']})\n"
            f"> 👤 Artist: `{current['uploader']}` | ⏱️ Duration: `{current['duration_str']}` | 🎚️ `{current['bitrate']}`\n"
        )
    if queue_list:
        text_lines.append(f"📋 **Up Next ({len(queue_list)} tracks):**")
        for idx, track in enumerate(queue_list[:10], start=1):
            text_lines.append(f"**{idx}.** [{track['title']}]({track['url']}) (`{track['duration_str']}`) by `{track['uploader']}`")
    else:
        text_lines.append("📋 **Up Next:** No queued tracks.")

    text_lines.append(f"\n💡 *Type `{prefix}mstop` to clear queue, `{prefix}skip` to skip track.*")
    text_msg = "\n".join(text_lines)

    return lines, "MUSIC QUEUE", text_msg

def handle_music_stop(bot, token, channel_id, state, guild_id=None):
    """
    Text Command: .mstop / .stopmusic / .vcstop
    Clears current channel queue and stops active VC playback if connected.
    """
    prefix = state.get("prefix", ".")
    if channel_id in MUSIC_QUEUE:
        del MUSIC_QUEUE[channel_id]

    vc_stopped = 0
    try:
        from .voice_engine import VOICE_MANAGER
        vc_stopped = VOICE_MANAGER.stop_playback(token, guild_id=guild_id)
    except Exception:
        pass

    lines = [
        "MUSIC ENGINE HALTED",
        "──────────────────────────────────────────",
        "Status: PLAYBACK STOPPED & QUEUE CLEARED",
        f"Play again: {prefix}mplay <song>"
    ]
    vc_note = " Active VC playback stopped." if vc_stopped else ""
    text_msg = f"⏹️ **Music Playback Halted!** Queue cleared and music engine reset.{vc_note}"
    return lines, "MUSIC STOPPED", text_msg

def handle_music_skip(bot, token, channel_id, state, guild_id=None):
    """
    Text Command: .skip
    Skips current playing song to the next song in the queue (and skips active VC track).
    """
    prefix = state.get("prefix", ".")
    vc_skipped = 0
    try:
        from .voice_engine import VOICE_MANAGER
        vc_skipped = VOICE_MANAGER.skip_track(token, guild_id=guild_id)
    except Exception:
        pass

    q_data = MUSIC_QUEUE.get(channel_id)
    if (not q_data or (not q_data.get('current') and not q_data.get('queue'))) and not vc_skipped:
        lines = [
            "SKIP TRACK",
            "──────────────────────────────────────────",
            "Status: NO ACTIVE TRACK TO SKIP"
        ]
        text_msg = f"⚠️ Nothing is currently playing to skip."
        return lines, "SKIP TRACK", text_msg
    if (not q_data or (not q_data.get('current') and not q_data.get('queue'))) and vc_skipped:
        return ["SKIPPED VC TRACK", "──────────────────────────────────────────", "Skipped active VC track."], "TRACK SKIPPED", "⏭️ **Skipped current VC track!**"

    old_track = q_data.get('current')
    if q_data.get('queue'):
        q_data['current'] = q_data['queue'].pop(0)
        new_track = q_data['current']
        lines = [
            "TRACK SKIPPED",
            "──────────────────────────────────────────",
            f"Skipped: {old_track['title'][:30] if old_track else 'Track'}",
            f"▶ Now Playing: {new_track['title'][:30]}"
        ]
        text_msg = f"⏭️ **Skipped track!** Now playing: **[{new_track['title']}]({new_track['url']})** (`{new_track['duration_str']}`)."
    else:
        q_data['current'] = None
        q_data['status'] = 'idle'
        lines = [
            "TRACK SKIPPED",
            "──────────────────────────────────────────",
            "Queue finished. No more tracks."
        ]
        text_msg = f"⏭️ **Skipped track!** Queue is now empty."

    return lines, "TRACK SKIPPED", text_msg

def handle_vcmusic(bot, token, channel_id, args, state, author_id=None, guild_id=None):
    """
    Text Command: .vcmusic [vc_channel_id] <query or URL> (alias: .vcplay)
    Joins your current (or specified) Voice Channel with DAVE E2EE and streams audio live,
    with direct stream link fallback when no VC session is active.
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "VOICE CHANNEL MUSIC PLAYER",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}vcmusic <song name or URL>",
            f"Direct: {prefix}vcmusic <vc_channel_id> <song>",
            f"Join:   {prefix}vcjoin [vc_channel_id] | {prefix}vcleave",
            "Examples:",
            f"  {prefix}vcmusic lofi beats",
            f"  {prefix}vcmusic sc:nujabes",
            "──────────────────────────────────────────",
            "Joins VC with DAVE E2EE & streams 48kHz Opus audio."
        ]
        text_msg = (
            f"🎙️ **[ VOICE CHANNEL MUSIC PLAYER ]**\n"
            f"• `{prefix}vcmusic <song / URL>` — Auto-join your VC & stream live audio (or `{prefix}vcjoin <vc_id>` first)\n"
            f"• `{prefix}vcmusic <vc_channel_id> <song>` — Join specific VC channel and play\n"
            f"• `{prefix}vcstop` / `{prefix}skip` / `{prefix}vcleave` — Control playback"
        )
        return lines, "VC MUSIC GUIDE", text_msg

    rest_args = args[1:]
    explicit_vc = None
    if len(rest_args) >= 2 and rest_args[0].isdigit() and len(rest_args[0]) >= 15:
        explicit_vc = rest_args[0]
        query = " ".join(rest_args[1:]).strip()
    else:
        query = " ".join(rest_args).strip()

    quality = state.get("music_quality", "high")
    vc_note = ""
    try:
        from .voice_engine import VOICE_MANAGER
        vc_res = VOICE_MANAGER.play_in_vc(
            token, query, channel_id=explicit_vc, guild_id=guild_id if not explicit_vc else None,
            user_id=author_id, quality=quality,
        )
        if vc_res.get("ok"):
            tr = vc_res["track"]
            lines = [
                f"🔊 PLAYING IN VC: {tr['title'][:28]}",
                "──────────────────────────────────────────",
                f"Channel: #{vc_res['channel_id']}",
                f"DAVE E2EE: v{vc_res['dave_version']} | {vc_res['mode'][:20]}",
                f"Duration: {tr['duration_str']} | Queue Pos: #{vc_res['queue_pos']}",
                "──────────────────────────────────────────",
                f"Controls: {prefix}skip | {prefix}vcstop | {prefix}vcleave",
            ]
            text_msg = (
                f"🎙️ **[ STREAMING LIVE IN VC `<#{vc_res['channel_id']}>` ]**\n"
                f"• **Track:** [{tr['title']}]({tr['url']})\n"
                f"• **Artist:** `{tr['uploader']}` | **Duration:** `{tr['duration_str']}`\n"
                f"• **Voice Security:** DAVE v{vc_res['dave_version']} (`{vc_res['mode']}`)\n"
                f"• **Stream Link:** [Open Audio Stream]({tr['audio_url']})"
            )
            return lines, f"VC PLAYING: {tr['title'][:20].upper()}", text_msg
        vc_note = vc_res.get("error") or ""
    except Exception as e:
        vc_note = str(e)

    info = extract_audio_info(query, quality=quality)

    if not info:
        lines = [
            f"VC Music: \"{query[:25]}\"",
            "──────────────────────────────────────────",
            "Status: STREAM EXTRACTION FAILED",
            vc_note[:46] if vc_note else "Verify URL or search terms."
        ]
        extra = f"\n• VC Status: `{vc_note}`" if vc_note else ""
        text_msg = f"❌ Unable to extract voice stream for `{query}`.{extra}"
        return lines, "VC STREAM FAILED", text_msg

    lines = [
        f"🎙️ VC STREAM: {info['title'][:30]}",
        "──────────────────────────────────────────",
        f"Artist: {info['uploader'][:22]}",
        f"Duration: {info['duration_str']} | Bitrate: {info['bitrate']}",
        f"Codec: {info['acodec']} | Format: .{info['ext']}",
        "──────────────────────────────────────────",
        vc_note[:46] if vc_note else "Voice Channel Stream Ready!"
    ]

    vc_status_line = (
        f"\n• ⚠️ **VC Playback Note:** {vc_note}"
        if vc_note else ""
    )
    text_msg = (
        f"🎙️ **[ VOICE CHANNEL AUDIO STREAM READY ]**\n"
        f"• **Title:** [{info['title']}]({info['url']})\n"
        f"• **Artist:** `{info['uploader']}`\n"
        f"• **Duration:** `{info['duration_str']}` | **Views:** `{info['views_str']}`\n"
        f"• **Voice Codec:** `{info['acodec']}` ({info['bitrate']})\n"
        f"• 🔊 **Direct Voice Stream Link:** [Listen Voice Audio Stream]({info['audio_url']})"
        f"{vc_status_line}"
    )

    return lines, f"VC STREAM: {info['title'][:20].upper()}", text_msg

def handle_vcvideo(bot, token, channel_id, args, state):
    """
    Text Command: .vcvideo <query or URL>
    Voice video / stream format inspector using yt-dlp.
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "VOICE VIDEO STREAM INSPECTOR",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}vcvideo <query or URL>",
            "Examples:",
            f"  {prefix}vcvideo 4k nature relaxation",
            f"  {prefix}vcvideo https://youtu.be/dQw4w9WgXcQ",
            "──────────────────────────────────────────",
            "Inspects video/audio codecs for streaming."
        ]
        text_msg = (
            f"📹 **[ VOICE VIDEO STREAM INSPECTOR ]**\n"
            f"Syntax: `{prefix}vcvideo <query or YouTube URL>`\n"
            f"Inspects video stream resolutions, codecs, and direct media URLs via `yt-dlp`."
        )
        return lines, "VC VIDEO GUIDE", text_msg

    query = " ".join(args[1:]).strip()
    quality = state.get("music_quality", "high")
    info = extract_audio_info(query, quality=quality)

    if not info:
        lines = [
            f"VC Video: \"{query[:25]}\"",
            "──────────────────────────────────────────",
            "Status: VIDEO EXTRACTION FAILED"
        ]
        text_msg = f"❌ Unable to extract video stream info for `{query}`."
        return lines, "VC VIDEO FAILED", text_msg

    lines = [
        f"📹 VC VIDEO: {info['title'][:30]}",
        "──────────────────────────────────────────",
        f"Channel: {info['uploader'][:22]}",
        f"Duration: {info['duration_str']} | Views: {info['views_str']}",
        f"Audio Codec: {info['acodec']}",
        "──────────────────────────────────────────",
        "Video Stream Spec Ready!"
    ]

    text_msg = (
        f"📹 **[ VOICE VIDEO MEDIA INSPECTED ]**\n"
        f"• **Title:** [{info['title']}]({info['url']})\n"
        f"• **Channel:** `{info['uploader']}`\n"
        f"• **Duration:** `{info['duration_str']}` | **Views:** `{info['views_str']}`\n"
        f"• **Codec:** `{info['acodec']}` | **Profile:** `{info['quality_label']}`\n"
        f"• 🎬 **Direct Stream URL:** [Access Media Stream]({info['audio_url']})"
    )

    return lines, f"VC VIDEO: {info['title'][:20].upper()}", text_msg

