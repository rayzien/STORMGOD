"""
commands/video_command.py — Multi-Source Video Downloader, Search & Quality Selector using yt-dlp
Mirrors music commands with 'v' prefix: .vdl, .vsearch, .vs / .vn, .vq
"""
import math

from .media_engine import (
    DEFAULT_PER_PAGE,
    DEFAULT_SEARCH_COUNT,
    SUPPORTED_SITES_SUMMARY,
    format_search_page,
    get_search_session,
    handle_quality_command,
    parse_selection_tokens,
    perform_media_search,
    save_search_session,
    start_download_job,
)


def handle_video_download(bot, token, channel_id, args, state, author_id):
    """
    Text Command: .vdl <url or query>
    Direct downloads video from YouTube or any yt-dlp supported site using active video quality.
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "VIDEO DIRECT DOWNLOADER",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}vdl <url or video query>",
            "Examples:",
            f"  {prefix}vdl https://youtu.be/dQw4w9WgXcQ",
            f"  {prefix}vdl https://www.tiktok.com/@user/video/123",
            f"  {prefix}vdl https://www.instagram.com/reel/xyz",
            "──────────────────────────────────────────",
            f"Search: {prefix}vsearch <query> | Quality: {prefix}vq show",
            "Sites: YouTube, TikTok, Instagram, X, Reddit, Vimeo, etc.",
        ]
        text_msg = (
            f"🎬 **[ VIDEO DIRECT DOWNLOADER ]**\n"
            f"• Usage: `{prefix}vdl <url or video query>`\n"
            f"• Supported: {SUPPORTED_SITES_SUMMARY}\n"
            f"• Search first: `{prefix}vsearch <query>`\n"
            f"• Quality: `{prefix}vq show` | `{prefix}vq set highest`"
        )
        return lines, "VIDEO DOWNLOADER GUIDE", text_msg

    target = " ".join(args[1:]).strip()
    quality = state.get("video_quality", "1080p")
    return start_download_job(
        bot=bot,
        token=token,
        channel_id=channel_id,
        items=[{"target": target, "title": target}],
        media_type="video",
        quality=quality,
        prefix=prefix,
    )


def handle_video_search(bot, token, channel_id, args, state, author_id):
    """
    Text Command: .vsearch <query>
    Real-time multi-source video search returning paginated 1, 2, 3, 4... results.
    Supports site prefixes: yt:<query>, bil:<query>, dm:<query>, or playlist URLs.
    """
    prefix = state.get("prefix", ".")
    query = " ".join(args[1:]).strip() if len(args) > 1 else ""

    if not query:
        lines = [
            "YT-DLP VIDEO SEARCH ENGINE",
            "──────────────────────────────────────────",
            f"Syntax: {prefix}vsearch <video query>",
            f"Pages:  {prefix}vs n (next) | {prefix}vs p / {prefix}vn p (prev)",
            f"Select: {prefix}vs 1  OR  {prefix}vs 1 2 3 4  OR  1-4",
            f"Direct: {prefix}vdl <url>",
            "Site Prefixes: yt:  bil:  dm:  (or playlist URL)",
            "──────────────────────────────────────────",
            f"Quality: {prefix}vq show | {prefix}vq set highest",
        ]
        text_msg = (
            f"🎬 **[ VIDEO SEARCH ENGINE ]**\n"
            f"• `{prefix}vsearch <query>` — Search YouTube (or `dm:` / `bil:` / playlist URL)\n"
            f"• `{prefix}vs n` / `{prefix}vs p` (or `{prefix}vn p`) — Next / Previous page\n"
            f"• `{prefix}vs 1` or `{prefix}vs 1 2 3 4` or `{prefix}vs 1-4` — Download video(s)\n"
            f"• `{prefix}vdl <url>` — Direct download from {SUPPORTED_SITES_SUMMARY}\n"
            f"• `{prefix}vq show` / `{prefix}vq set highest` — Manage video quality"
        )
        return lines, "VIDEO SEARCH GUIDE", text_msg

    results, clean_query, source_label = perform_media_search(query, max_results=DEFAULT_SEARCH_COUNT)
    if not results:
        lines = [
            f"Video Search: \"{clean_query[:28]}\"",
            f"Source: {source_label}",
            "──────────────────────────────────────────",
            "Status: NO VIDEO RESULTS FOUND",
            "Try adjusting your search terms.",
        ]
        text_msg = f"❌ No videos found on `{source_label}` for `{clean_query}`."
        return lines, "VIDEO SEARCH FAILED", text_msg

    session = save_search_session(
        media_type="video",
        channel_id=channel_id,
        author_id=author_id,
        query=clean_query,
        source=source_label,
        results=results,
        per_page=DEFAULT_PER_PAGE,
    )
    return format_search_page(session, prefix, media_type="video")


def handle_video_select(bot, token, channel_id, args, state, author_id):
    """
    Text Commands:
      .vs n / .vs next                  -> next page
      .vs p / .vs prev / .vn p          -> previous page
      .vs page <num>                    -> jump to page
      .vs <1> [2 3 4 ...] / <1-4>       -> download one or multiple videos from last search
    """
    prefix = state.get("prefix", ".")
    if len(args) < 2:
        lines = [
            "VIDEO SELECT & PAGINATION",
            "──────────────────────────────────────────",
            f"Next Page: {prefix}vs n",
            f"Prev Page: {prefix}vs p  (or {prefix}vn p)",
            f"Download:  {prefix}vs 1  |  {prefix}vs 1 2 3 4  |  {prefix}vs 1-4",
            "──────────────────────────────────────────",
            f"Run {prefix}vsearch <query> first to load results.",
        ]
        text_msg = (
            f"Usage:\n"
            f"• `{prefix}vs n` / `{prefix}vs p` (or `{prefix}vn p`) — Turn pages\n"
            f"• `{prefix}vs 1` or `{prefix}vs 1 2 3 4` or `{prefix}vs 1-4` — Download video(s)"
        )
        return lines, "VIDEO SELECT GUIDE", text_msg

    session = get_search_session("video", channel_id, author_id)
    if not session or not session.get("results"):
        lines = [
            "VIDEO SELECT EXPIRED",
            "──────────────────────────────────────────",
            "No active video search session found.",
            f"Run {prefix}vsearch <query> first.",
        ]
        text_msg = f"❌ No active video search session. Run `{prefix}vsearch <query>` first."
        return lines, "NO SEARCH SESSION", text_msg

    results = session["results"]
    total_pages = max(1, math.ceil(len(results) / session.get("per_page", DEFAULT_PER_PAGE)))
    sub = args[1].lower()

    # Pagination: next
    if sub in ("n", "next", ">"):
        if session["page"] >= total_pages:
            lines = [
                f"Already on last page ({session['page']}/{total_pages}).",
                f"Use {prefix}vs p or {prefix}vn p to go back.",
                f"Or download: {prefix}vs 1 2 3",
            ]
            return lines, "LAST PAGE", f"ℹ️ Already on the last page (**{session['page']}/{total_pages}**)."
        session["page"] += 1
        return format_search_page(session, prefix, media_type="video")

    # Pagination: previous
    if sub in ("p", "prev", "previous", "<", "back"):
        if session["page"] <= 1:
            lines = [
                f"Already on first page (1/{total_pages}).",
                f"Use {prefix}vs n to go forward.",
                f"Or download: {prefix}vs 1 2 3",
            ]
            return lines, "FIRST PAGE", f"ℹ️ Already on the first page (**1/{total_pages}**)."
        session["page"] -= 1
        return format_search_page(session, prefix, media_type="video")

    # Pagination: jump to explicit page
    if sub == "page" and len(args) >= 3 and args[2].isdigit():
        target_page = max(1, min(int(args[2]), total_pages))
        session["page"] = target_page
        return format_search_page(session, prefix, media_type="video")

    # Download one or multiple items: .vs 1 | .vs 1 2 3 4 | .vs 1,2,3 | .vs 1-4
    indices, invalid = parse_selection_tokens(args[1:], len(results))
    if not indices:
        lines = [
            "INVALID VIDEO SELECTION",
            "──────────────────────────────────────────",
            f"Invalid input: {' '.join(args[1:])[:36]}",
            f"Valid video range: 1 to {len(results)}",
            f"Examples: {prefix}vs 1 | {prefix}vs 1 2 3 4 | {prefix}vs 1-4",
            f"Pages: {prefix}vs n | {prefix}vs p / {prefix}vn p",
        ]
        text_msg = (
            f"⚠️ Invalid selection `{' '.join(args[1:])}`. Choose numbers `1-{len(results)}` "
            f"(e.g. `{prefix}vs 1`, `{prefix}vs 1 2 3 4`, or `{prefix}vs 1-4`)."
        )
        return lines, "INVALID SELECTION", text_msg

    items = [{"target": results[i]["url"], "title": results[i]["title"]} for i in indices]
    quality = state.get("video_quality", "1080p")
    ack_lines, ack_title, ack_text = start_download_job(
        bot=bot,
        token=token,
        channel_id=channel_id,
        items=items,
        media_type="video",
        quality=quality,
        prefix=prefix,
    )
    if invalid:
        note = f"Skipped out-of-range: {', '.join(invalid[:8])}"
        ack_lines.append(note)
        ack_text += f"\n⚠️ {note}"
    return ack_lines, ack_title, ack_text


def handle_video_quality(bot, token, channel_id, args, state, update_state_func):
    """
    Text Command: .vq [show | set <preset>]  (alias: .vquality)
    Shows all video quality presets + default, or sets active video quality.
    """
    return handle_quality_command("video", args, state, update_state_func)
