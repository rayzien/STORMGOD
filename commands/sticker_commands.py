"""
commands/sticker_commands.py — Sticker Collection Manager for STORM GOD (Pure ASCII + REST Fallback)
"""
import json
import os
import threading

from utils import BASE_DIR, discord_api_headers, discord_http_request, extract_guilds_from_session, get_registered_discord_bot, normalize_token
import utils

STICKER_FILE = os.path.join(BASE_DIR, "sticker_collection.json")
_STICKER_LOCK = threading.RLock()


def load_sticker_collection():
    with _STICKER_LOCK:
        return _load_sticker_collection_unlocked()


def _load_sticker_collection_unlocked():
    if os.path.exists(STICKER_FILE):
        try:
            with open(STICKER_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("servers", {})
                return data
        except Exception:
            pass
    return {"servers": {}}


def save_sticker_collection(data):
    with _STICKER_LOCK:
        _save_sticker_collection_unlocked(data)


def _save_sticker_collection_unlocked(data):
    import tempfile
    payload = data if isinstance(data, dict) else {"servers": {}}
    target_dir = os.path.dirname(os.path.abspath(STICKER_FILE)) or BASE_DIR
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=target_dir, prefix=".stickers_", suffix=".tmp", mode="w", encoding="utf-8", delete=False) as tf:
            tmp_path = tf.name
            json.dump(payload, tf, indent=2)
        os.replace(tmp_path, STICKER_FILE)
    except Exception as e:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        print(f"[STORMGOD STICKER] Save error: {e}")


def _send_sticker_url(bot, token, channel_id, url):
    if bot is not None:
        try:
            resp = bot.sendMessage(channel_id, url)
            st = getattr(resp, "status_code", None)
            if st is None or st in (200, 201):
                return True
        except Exception:
            pass
    return bool(utils.send_text_to_discord(token, channel_id, url))


def handle_add_sticker(bot, token, channel_id, args, guild_id):
    """Usage: .add sticker — Collects all custom stickers from current server."""
    if not guild_id:
        lines = [
            "STICKER COLLECTOR ERROR",
            "------------------------------------------",
            "Error: Must be used inside a server (guild).",
            "DMs do not have custom stickers.",
        ]
        return lines, "STICKER ERROR", "This command must be used inside a server (not in DMs)."

    tok = normalize_token(token or "")
    headers = discord_api_headers(tok)

    try:
        guild_name = "Unknown Server"
        reg_bot = get_registered_discord_bot(tok)
        if reg_bot is not None:
            for g in extract_guilds_from_session(getattr(getattr(reg_bot, "gateway", None), "session", None)):
                if str(g.get("id")) == str(guild_id) and g.get("name"):
                    guild_name = str(g["name"])
                    break
        if guild_name == "Unknown Server":
            guild_r = discord_http_request("GET", f"https://discord.com/api/v9/guilds/{guild_id}", tok, headers=headers, content_type=None, timeout=10)
            if guild_r.status_code == 200:
                guild_name = guild_r.json().get("name", "Unknown Server")

        r = discord_http_request("GET", f"https://discord.com/api/v9/guilds/{guild_id}/stickers", tok, headers=headers, content_type=None, timeout=10)
        if r.status_code != 200:
            lines = [
                "STICKER FETCH FAILED",
                "------------------------------------------",
                f"Server: {guild_name}",
                f"HTTP Status: {r.status_code}",
                "Could not fetch stickers from this server.",
            ]
            return lines, "FETCH FAILED", f"Failed to fetch stickers from {guild_name} (HTTP {r.status_code})."

        stickers_data = r.json()
        if not stickers_data:
            lines = [
                "NO STICKERS FOUND",
                "------------------------------------------",
                f"Server: {guild_name}",
                "This server has no custom stickers.",
            ]
            return lines, "NO STICKERS", f"No custom stickers found in {guild_name}."

        with _STICKER_LOCK:
            collection = _load_sticker_collection_unlocked()
            sticker_entries = []
            for s in stickers_data:
                sid = s.get("id", "")
                fmt = s.get("format_type", 1)
                ext = "json" if fmt == 3 else ("gif" if fmt == 4 else "png")
                s_url = f"https://media.discordapp.net/stickers/{sid}.{ext}" + ("" if fmt in (3, 4) else "?size=160")
                sticker_entries.append({
                    "name": s.get("name", "unknown"),
                    "id": sid,
                    "description": s.get("description", ""),
                    "format_type": fmt,
                    "url": s_url,
                })

            collection["servers"][str(guild_id)] = {
                "name": guild_name,
                "stickers": sticker_entries,
            }
            _save_sticker_collection_unlocked(collection)

        lines = [
            "STICKER COLLECTION UPDATED",
            "------------------------------------------",
            f"Server: {guild_name}",
            f"Stickers Added: {len(sticker_entries)}",
            "------------------------------------------",
        ]
        for i, se in enumerate(sticker_entries[:8], 1):
            lines.append(f"  {i}. {se['name']}")
        if len(sticker_entries) > 8:
            lines.append(f"  ... and {len(sticker_entries) - 8} more")

        text_msg = f"Saved {len(sticker_entries)} sticker(s) from {guild_name}. Run .c or .sticker <name>"
        return lines, "STICKERS COLLECTED", text_msg
    except Exception as e:
        return [
            "STICKER COLLECTOR ERROR",
            "------------------------------------------",
            f"Error: {str(e)[:50]}",
        ], "STICKER ERROR", f"Sticker collection failed: {e}"


def handle_sticker_collection(bot, token, channel_id, args):
    """Usage: .c [server_name] — View sticker collection."""
    collection = load_sticker_collection()
    servers = collection.get("servers", {}) if isinstance(collection, dict) else {}

    if not servers:
        lines = [
            "STICKER COLLECTION EMPTY",
            "------------------------------------------",
            "No stickers collected yet.",
            "Use .add sticker in a server to start collecting.",
        ]
        return lines, "EMPTY COLLECTION", "No stickers collected yet. Use `.add sticker` in a server to start."

    filter_name = " ".join(args[1:]).strip().lower() if len(args) > 1 else ""
    matched = (
        {gid: data for gid, data in servers.items() if filter_name in data.get("name", "").lower()}
        if filter_name
        else servers
    )

    if not matched:
        return [
            "NO MATCHING SERVER",
            "------------------------------------------",
            f"No collection found for: '{filter_name}'",
            "Use .c to see all servers.",
        ], "NOT FOUND", f"No sticker collection found matching '{filter_name}'."

    lines = ["STICKER COLLECTION", "------------------------------------------"]
    total_stickers = 0
    for gid, data in matched.items():
        server_name = data.get("name", "Unknown")
        stickers = data.get("stickers", [])
        total_stickers += len(stickers)
        lines.append(f"Server: {server_name} ({len(stickers)} stickers)")
        for i, s in enumerate(stickers[:6], 1):
            lines.append(f"  {i}. {s['name']}")
        if len(stickers) > 6:
            lines.append(f"  ... +{len(stickers) - 6} more")
        lines.append("")

    lines.append(f"Total: {total_stickers} stickers across {len(matched)} server(s)")
    lines.append("Send one: .sticker <name>")
    return lines, "STICKER COLLECTION", f"Total: {total_stickers} stickers across {len(matched)} server(s)."


def handle_send_sticker(bot, token, channel_id, args):
    """Usage: .sticker <name> — Sends a collected sticker URL."""
    if len(args) < 2:
        return [
            "STICKER USAGE",
            "------------------------------------------",
            "Syntax: .sticker <name>",
            "Example: .sticker wave",
            "Use .c to see your collection.",
        ], "STICKER USAGE", "Usage: `.sticker <name>`"

    search_name = " ".join(args[1:]).strip().lower()
    collection = load_sticker_collection()
    servers = collection.get("servers", {}) if isinstance(collection, dict) else {}

    found = None
    for data in servers.values():
        for s in data.get("stickers", []):
            sname = str(s.get("name", "")).lower()
            if sname == search_name or search_name in sname:
                found = s
                break
        if found:
            break

    if not found:
        return [
            "STICKER NOT FOUND",
            "------------------------------------------",
            f"No sticker matching: '{search_name}'",
            "Use .c to view your collection.",
        ], "NOT FOUND", f"No sticker named '{search_name}' found in your collection."

    out_url = str(found.get("url") or "")
    if found.get("format_type") == 3:
        out_url = f"[{found.get('name', 'sticker')}] {out_url}"
    if _send_sticker_url(bot, token, channel_id, out_url):
        return None, None, None
    return [f"Failed to send sticker '{found.get('name')}'."], "STICKER SEND FAILED", ""
