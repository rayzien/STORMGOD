"""
cogs/saved.py — Plug-and-play Message Saver Cog for STORM GOD.
Reply to any message with `.save [note]` to store the whole message
(content, author, attachments, embeds, jump URL, timestamp) in SQLite.
Browse, view, search, and delete saved messages with `.saved`.
"""
import json
import math
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone

import requests

from utils import BASE_DIR
import supabase_db

COG = {
    "name": "saved",
    "version": "1.1.0",
    "author": "stormgod",
    "description": "Save replied-to messages to Supabase storm_saved_messages (or SQLite fallback)",
    "enabled": True,
}

DB_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DB_DIR, "saved_messages.db")
_DB_LOCK = threading.RLock()
PER_PAGE = 8


def _get_conn():
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS saved_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id TEXT,
            channel_id TEXT,
            guild_id TEXT,
            author_id TEXT,
            author_name TEXT,
            saved_by_id TEXT,
            saved_by_name TEXT,
            content TEXT,
            attachments_json TEXT,
            embeds_json TEXT,
            message_timestamp TEXT,
            note TEXT,
            jump_url TEXT,
            saved_at TEXT
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_saved_msg_id ON saved_messages(message_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_saved_at ON saved_messages(saved_at)")
    conn.commit()
    return conn


def _trim(text, limit):
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)] + "..."


def _wrap_lines(text, width=56, max_lines=14):
    raw_lines = str(text or "").splitlines() or ["(empty message)"]
    out = []
    for raw in raw_lines:
        s = raw
        if not s:
            out.append("")
            continue
        while len(s) > width:
            out.append(s[:width])
            s = s[width:]
            if len(out) >= max_lines:
                out[-1] = out[-1][: max(1, width - 3)] + "..."
                return out
        out.append(s)
        if len(out) >= max_lines:
            return out
    return out


def _fetch_message_from_api(token, channel_id, message_id):
    headers = {"Authorization": token, "User-Agent": "Mozilla/5.0"}
    url = f"https://discord.com/api/v9/channels/{channel_id}/messages/{message_id}"
    try:
        r = requests.get(url, headers=headers, timeout=10)
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        print(f"[SAVED COG] Failed to fetch referenced message: {e}")
    return None


def _build_jump_url(guild_id, channel_id, message_id):
    if not channel_id or not message_id:
        return ""
    if guild_id:
        return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"
    return f"https://discord.com/channels/@me/{channel_id}/{message_id}"


def _extract_attachments(msg):
    items = []
    for att in msg.get("attachments") or []:
        items.append({
            "filename": att.get("filename") or "file",
            "url": att.get("url") or att.get("proxy_url") or "",
            "size": att.get("size") or 0,
            "content_type": att.get("content_type") or "",
        })
    return items


def _extract_embeds(msg):
    items = []
    for emb in msg.get("embeds") or []:
        fields = [
            {"name": f.get("name", ""), "value": f.get("value", "")}
            for f in (emb.get("fields") or [])
        ]
        items.append({
            "title": emb.get("title") or "",
            "description": emb.get("description") or "",
            "url": emb.get("url") or "",
            "fields": fields,
        })
    return items


def save_message_record(target_msg, ctx, note=""):
    msg_id = str(target_msg.get("id") or "")
    channel_id = str(target_msg.get("channel_id") or ctx.channel_id or "")
    guild_id = str(target_msg.get("guild_id") or ctx.guild_id or "")
    author = target_msg.get("author") or {}
    author_id = str(author.get("id") or "")
    author_name = author.get("global_name") or author.get("username") or "Unknown"
    content = target_msg.get("content") or ""
    attachments = _extract_attachments(target_msg)
    embeds = _extract_embeds(target_msg)
    msg_ts = str(target_msg.get("timestamp") or "")
    jump_url = _build_jump_url(guild_id, channel_id, msg_id)
    saved_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    record = {
        "message_id": msg_id,
        "channel_id": channel_id,
        "guild_id": guild_id,
        "author_id": author_id,
        "author_name": author_name,
        "saved_by_id": str(ctx.author_id or ""),
        "saved_by_name": str(ctx.author_name or ""),
        "content": content,
        "attachments_json": json.dumps(attachments),
        "embeds_json": json.dumps(embeds),
        "message_timestamp": msg_ts,
        "note": note,
        "jump_url": jump_url,
        "saved_at": saved_at,
    }
    info = {
        "author_name": author_name,
        "content": content,
        "attachments": attachments,
        "embeds": embeds,
        "jump_url": jump_url,
        "note": note,
        "saved_at": saved_at,
    }

    if supabase_db.is_enabled():
        ok, sb_id, already = supabase_db.save_message(record)
        if ok and sb_id is not None:
            info["backend"] = "Supabase"
            return sb_id, already, info

    info["backend"] = "SQLite DB"
    with _DB_LOCK:
        conn = _get_conn()
        try:
            if msg_id:
                existing = conn.execute(
                    "SELECT id FROM saved_messages WHERE message_id = ? LIMIT 1",
                    (msg_id,),
                ).fetchone()
                if existing:
                    return int(existing["id"]), True, info

            cur = conn.execute(
                """
                INSERT INTO saved_messages (
                    message_id, channel_id, guild_id, author_id, author_name,
                    saved_by_id, saved_by_name, content, attachments_json,
                    embeds_json, message_timestamp, note, jump_url, saved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id, channel_id, guild_id, author_id, author_name,
                    str(ctx.author_id or ""), str(ctx.author_name or ""),
                    content, json.dumps(attachments), json.dumps(embeds),
                    msg_ts, note, jump_url, saved_at,
                ),
            )
            conn.commit()
            return int(cur.lastrowid), False, info
        finally:
            conn.close()


def handle_save(ctx):
    """
    Text Command: .save [optional note]
    Reply to any Discord message to save its full content to SQLite database.
    """
    prefix = ctx.prefix
    raw_msg = ctx.message or {}
    note = " ".join(ctx.args[1:]).strip() if len(ctx.args) > 1 else ""

    target_msg = raw_msg.get("referenced_message")
    if not target_msg:
        ref = raw_msg.get("message_reference") or {}
        ref_msg_id = ref.get("message_id")
        ref_chan_id = ref.get("channel_id") or ctx.channel_id
        if ref_msg_id:
            target_msg = _fetch_message_from_api(ctx.token, ref_chan_id, ref_msg_id)
            if not target_msg:
                lines = [
                    "SAVE FAILED",
                    "──────────────────────────────────────────",
                    "Could not fetch the replied-to message.",
                    "It may have been deleted or lack permissions.",
                ]
                return lines, "SAVE FAILED", "❌ Could not fetch the replied-to message from Discord."
        else:
            lines = [
                "MESSAGE SAVER",
                "──────────────────────────────────────────",
                f"Reply to any message and type: {prefix}save [optional note]",
                f"View saved messages:           {prefix}saved",
                f"Search saved messages:         {prefix}saved search <word>",
                f"View full message by ID:       {prefix}saved <id>",
                f"Delete saved message:          {prefix}saved del <id>",
            ]
            text_msg = (
                f"💾 **Usage:** Reply to any message and type `{prefix}save [optional note]`.\n"
                f"View later with `{prefix}saved`, `{prefix}saved <id>`, or `{prefix}saved search <query>`."
            )
            return lines, "SAVE MESSAGE GUIDE", text_msg

    record_id, already_saved, info = save_message_record(target_msg, ctx, note=note)
    att_count = len(info["attachments"])
    emb_count = len(info["embeds"])
    preview = _trim(info["content"] or "(no text content)", 46)

    if already_saved:
        lines = [
            f"Already saved as #{record_id}!",
            "──────────────────────────────────────────",
            f"Author: {info['author_name']}",
            f"Preview: {preview}",
            f"View: {prefix}saved {record_id}",
        ]
        text_msg = f"ℹ️ That message is already saved as **#{record_id}**. View with `{prefix}saved {record_id}`."
        return lines, f"ALREADY SAVED (#{record_id})", text_msg

    lines = [
        f"Saved ID: #{record_id} ({info.get('backend', 'DB')})",
        "──────────────────────────────────────────",
        f"Author: {info['author_name']}",
        f"Preview: {preview}",
        f"Attachments: {att_count} | Embeds: {emb_count}",
    ]
    if note:
        lines.append(f"Note: {_trim(note, 46)}")
    lines.append("──────────────────────────────────────────")
    lines.append(f"View: {prefix}saved {record_id}  |  List: {prefix}saved")

    text_msg = (
        f"💾 **Saved message as `#{record_id}`**\n"
        f"• **Author:** `{info['author_name']}`\n"
        f"• **Attachments:** `{att_count}` | **Embeds:** `{emb_count}`\n"
    )
    if note:
        text_msg += f"• **Note:** {note}\n"
    if info["jump_url"]:
        text_msg += f"• **Jump:** {info['jump_url']}\n"
    text_msg += f"View full message: `{prefix}saved {record_id}`"

    return lines, f"MESSAGE SAVED (#{record_id})", text_msg


def _format_single_saved(row, prefix):
    attachments = json.loads(row["attachments_json"] or "[]")
    embeds = json.loads(row["embeds_json"] or "[]")
    content = row["content"] or "(no text content)"

    lines = [
        f"ID: #{row['id']} | Author: {row['author_name']}",
        f"Saved: {row['saved_at']}",
    ]
    if row["note"]:
        lines.append(f"Note: {_trim(row['note'], 48)}")
    lines.append("──────────────────────────────────────────")
    lines.extend(_wrap_lines(content, width=56, max_lines=14))
    if attachments:
        lines.append("──────────────────────────────────────────")
        lines.append(f"Attachments ({len(attachments)}):")
        for att in attachments[:4]:
            lines.append(f"  - {_trim(att.get('filename', 'file'), 46)}")
    if embeds:
        lines.append(f"Embeds ({len(embeds)}):")
        for emb in embeds[:3]:
            label = emb.get("title") or emb.get("description") or "(embed)"
            lines.append(f"  - {_trim(label, 46)}")
    lines.append("──────────────────────────────────────────")
    lines.append(f"Delete: {prefix}saved del {row['id']} | List: {prefix}saved")

    text_lines = [
        f"💾 **[ SAVED MESSAGE #{row['id']} ]**",
        f"• **Author:** `{row['author_name']}` | **Saved:** `{row['saved_at']}`",
    ]
    if row["note"]:
        text_lines.append(f"• **Note:** {row['note']}")
    if row["jump_url"]:
        text_lines.append(f"• **Link:** {row['jump_url']}")
    text_lines.append(f"\n{content}")

    if attachments:
        text_lines.append(f"\n**Attachments ({len(attachments)}):**")
        for att in attachments:
            text_lines.append(f"• [{att.get('filename', 'file')}]({att.get('url', '')})")
    if embeds:
        text_lines.append(f"\n**Embeds ({len(embeds)}):**")
        for emb in embeds:
            t = emb.get("title") or "Embed"
            d = emb.get("description") or ""
            text_lines.append(f"• **{t}** — {_trim(d, 200)}")

    return lines, f"SAVED #{row['id']}", "\n".join(text_lines)


def _format_saved_list(rows, total, page, prefix, title_label="SAVED MESSAGES", query=None):
    total_pages = max(1, math.ceil(total / PER_PAGE))
    page = max(1, min(page, total_pages))

    lines = [
        f"Total: {total} | Page {page}/{total_pages}" + (f" | Filter: {_trim(query, 20)}" if query else ""),
        "──────────────────────────────────────────",
    ]
    text_lines = [
        f"💾 **[ {title_label} — Page {page}/{total_pages} ({total} total) ]**\n"
    ]

    for row in rows:
        atts = json.loads(row["attachments_json"] or "[]")
        embs = json.loads(row["embeds_json"] or "[]")
        extras = []
        if atts:
            extras.append(f"{len(atts)} file")
        if embs:
            extras.append(f"{len(embs)} emb")
        if row["note"]:
            extras.append(f"note:{_trim(row['note'], 14)}")
        extra_str = f" [{', '.join(extras)}]" if extras else ""
        preview = _trim(row["content"] or "(attachment/embed)", 36)
        lines.append(f"#{row['id']:<3} {row['author_name'][:14]}: {preview}{extra_str[:16]}")

        text_lines.append(
            f"**#{row['id']}** `{row['author_name']}` — {preview}{extra_str}"
        )

    lines.append("──────────────────────────────────────────")
    lines.append(f"View: {prefix}saved <id> | Del: {prefix}saved del <id>")
    lines.append(f"Page: {prefix}saved list <page> | Search: {prefix}saved search <word>")
    text_lines.append(
        f"\nView full: `{prefix}saved <id>` | Delete: `{prefix}saved del <id>` | Search: `{prefix}saved search <query>`"
    )
    return lines, f"{title_label} ({page}/{total_pages})", "\n".join(text_lines)


def handle_saved(ctx):
    """
    Text Command:
      .saved [page]
      .saved <id> / .saved view <id>
      .saved search <query>
      .saved del <id>
      .saved clear confirm
    """
    prefix = ctx.prefix
    args = ctx.args
    sub = args[1].lower() if len(args) > 1 else "list"

    # .saved clear confirm
    if sub == "clear":
        if len(args) >= 3 and args[2].lower() == "confirm":
            deleted = None
            if supabase_db.is_enabled():
                ok, cnt = supabase_db.clear_saved_messages()
                if ok:
                    deleted = cnt
            if deleted is None:
                with _DB_LOCK:
                    conn = _get_conn()
                    try:
                        cur = conn.execute("DELETE FROM saved_messages")
                        conn.commit()
                        deleted = cur.rowcount
                    finally:
                        conn.close()
            return [f"Cleared {deleted} saved message(s)."], "SAVED CLEARED", f"🗑️ Cleared **{deleted}** saved message(s)."
        return (
            [f"This deletes ALL saved messages.", f"Confirm with: {prefix}saved clear confirm"],
            "CONFIRM CLEAR",
            f"⚠️ To delete all saved messages, run `{prefix}saved clear confirm`.",
        )

    # .saved del <id>
    if sub in ("del", "delete", "rm", "remove"):
        if len(args) < 3 or not args[2].isdigit():
            return [f"Usage: {prefix}saved del <id>"], "SAVED DELETE", f"Usage: `{prefix}saved del <id>`"
        rid = int(args[2])
        deleted = None
        if supabase_db.is_enabled():
            ok, cnt = supabase_db.delete_saved_message(rid)
            if ok:
                deleted = cnt
        if deleted is None:
            with _DB_LOCK:
                conn = _get_conn()
                try:
                    cur = conn.execute("DELETE FROM saved_messages WHERE id = ?", (rid,))
                    conn.commit()
                    deleted = cur.rowcount
                finally:
                    conn.close()
        if deleted:
            return [f"Deleted saved message #{rid}."], "SAVED DELETED", f"🗑️ Deleted saved message **#{rid}**."
        return [f"Saved message #{rid} not found."], "NOT FOUND", f"❌ Saved message **#{rid}** not found."

    def _fetch_one(rid_val):
        if supabase_db.is_enabled():
            ok, sb_row = supabase_db.get_saved_message(rid_val)
            if ok:
                return sb_row
        with _DB_LOCK:
            conn = _get_conn()
            try:
                return conn.execute("SELECT * FROM saved_messages WHERE id = ?", (rid_val,)).fetchone()
            finally:
                conn.close()

    # .saved view <id>
    if sub == "view" and len(args) >= 3 and args[2].isdigit():
        rid = int(args[2])
        row = _fetch_one(rid)
        if not row:
            return [f"Saved message #{rid} not found."], "NOT FOUND", f"❌ Saved message **#{rid}** not found."
        return _format_single_saved(row, prefix)

    # .saved <id> — if exact record ID exists, view it; otherwise treat as page if small
    if sub.isdigit():
        rid = int(sub)
        row = _fetch_one(rid)
        if row:
            return _format_single_saved(row, prefix)
        page = max(1, rid)
        sub = "list"
    else:
        page = 1

    # .saved search <query>
    if sub == "search":
        query = " ".join(args[2:]).strip()
        if not query:
            return [f"Usage: {prefix}saved search <query>"], "SAVED SEARCH", f"Usage: `{prefix}saved search <query>`"
        rows = None
        total = 0
        if supabase_db.is_enabled():
            ok, sb_total, sb_rows = supabase_db.search_saved_messages(query, limit=PER_PAGE)
            if ok:
                total, rows = sb_total, sb_rows
        if rows is None:
            like = f"%{query}%"
            with _DB_LOCK:
                conn = _get_conn()
                try:
                    total = conn.execute(
                        "SELECT COUNT(*) AS c FROM saved_messages WHERE content LIKE ? OR author_name LIKE ? OR note LIKE ?",
                        (like, like, like),
                    ).fetchone()["c"]
                    rows = conn.execute(
                        """
                        SELECT * FROM saved_messages
                        WHERE content LIKE ? OR author_name LIKE ? OR note LIKE ?
                        ORDER BY id DESC LIMIT ?
                        """,
                        (like, like, like, PER_PAGE),
                    ).fetchall()
                finally:
                    conn.close()
        if not rows:
            return [f"No saved messages match '{query}'."], "SAVED SEARCH", f"No saved messages matching `{query}`."
        return _format_saved_list(rows, total, 1, prefix, title_label="SAVED SEARCH", query=query)

    # .saved [page] / .saved list [page]
    if sub in ("list", "ls") and len(args) >= 3 and args[2].isdigit():
        page = max(1, int(args[2]))

    total = None
    rows = None
    if supabase_db.is_enabled():
        ok, sb_total, sb_rows = supabase_db.list_saved_messages(limit=PER_PAGE, offset=(page - 1) * PER_PAGE)
        if ok:
            total, rows = sb_total, sb_rows
            if total > 0 and page > max(1, math.ceil(total / PER_PAGE)):
                page = max(1, math.ceil(total / PER_PAGE))
                ok2, sb_total2, sb_rows2 = supabase_db.list_saved_messages(limit=PER_PAGE, offset=(page - 1) * PER_PAGE)
                if ok2:
                    total, rows = sb_total2, sb_rows2
    if total is None:
        with _DB_LOCK:
            conn = _get_conn()
            try:
                total = conn.execute("SELECT COUNT(*) AS c FROM saved_messages").fetchone()["c"]
                if total > 0:
                    total_pages = max(1, math.ceil(total / PER_PAGE))
                    page = max(1, min(page, total_pages))
                    offset = (page - 1) * PER_PAGE
                    rows = conn.execute(
                        "SELECT * FROM saved_messages ORDER BY id DESC LIMIT ? OFFSET ?",
                        (PER_PAGE, offset),
                    ).fetchall()
                else:
                    rows = []
            finally:
                conn.close()

    if total == 0:
        lines = [
            "No saved messages in database yet.",
            "──────────────────────────────────────────",
            f"Reply to any message and type: {prefix}save",
            f"Optional note:                 {prefix}save important",
        ]
        return lines, "SAVED MESSAGES", f"No saved messages yet. Reply to any message with `{prefix}save`!"

    return _format_saved_list(rows, total, page, prefix)


def setup(registry):
    registry.register_command(
        "save",
        handle_save,
        desc="Reply to a message to save its full content to SQLite DB.",
        usage=".save [optional note]",
    )
    registry.register_command(
        "saved",
        handle_saved,
        aliases=["saves", "savedlist"],
        desc="Browse, view, search, or delete saved messages.",
        usage=".saved [page | <id> | search <q> | del <id>]",
    )
