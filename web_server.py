import os
import json
import time
import asyncio
import http.server
import socketserver
import threading
import webbrowser
from utils import read_config, write_config

# SIGNATURE: DEPLOYED_BY_RAYZIEN_SECURE_HASH_8F3B92

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_FILE = os.path.join(BASE_DIR, "pages", "index.html")

WS_CLIENTS = set()
LOGS = []
ACCOUNTS_STATE = {"connected": 0, "configured": 0, "accounts": []}
MEDIA_STATE = {"status": "IDLE", "active": 0, "failed": 0, "last_title": ""}
_MEDIA_LOCK = threading.Lock()
CMD_ACTIVITY = {"status": "IDLE", "current": "", "author": "", "time": "", "history": []}
_CMD_LOCK = threading.Lock()
HISTORY_FILE = os.path.join(BASE_DIR, "history.json")

def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            entries = []
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if not content:
                    return []
                if content.startswith("["):
                    return json.loads(content)
                for line in content.splitlines():
                    line_str = line.strip()
                    if line_str:
                        try:
                            entries.append(json.loads(line_str))
                        except Exception: pass
            return entries
        except Exception as e:
            print(f"[HISTORY] Error loading history: {e}")
    return []

def save_history():
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            for entry in STRUCTURED_LOGS:
                f.write(json.dumps(entry) + "\n")
    except Exception as e:
        print(f"[HISTORY] Error saving history: {e}")

STRUCTURED_LOGS = load_history()

_loop = None

def get_sf_time_str():
    from datetime import datetime, timezone, timedelta
    now_utc = datetime.now(timezone.utc)
    sf_time = now_utc - timedelta(hours=8)
    return sf_time.strftime("%H:%M:%S")

def add_log(msg):
    global _loop
    t_str = get_sf_time_str()
    log_entry = {"time": t_str, "msg": msg}
    LOGS.append(log_entry)
    if len(LOGS) > 500:
        LOGS.pop(0)
    
    _broadcast(json.dumps({"type": "log", "data": log_entry}))

def add_log_structured(name, rarity, image_url="", details="", bot_source="STORMGOD", status="success"):
    t_str = get_sf_time_str()
    log_entry = {
        "time": t_str,
        "name": name,
        "rarity": rarity,
        "image_url": image_url,
        "details": details,
        "bot_source": bot_source,
        "status": status
    }
    STRUCTURED_LOGS.insert(0, log_entry)
    if len(STRUCTURED_LOGS) > 1000:
        STRUCTURED_LOGS.pop()
        
    save_history()
    _broadcast(json.dumps({"type": "structured_log", "data": log_entry}))

def clear_history():
    global STRUCTURED_LOGS
    STRUCTURED_LOGS = []
    save_history()
    _broadcast(json.dumps({"type": "history_cleared"}))

def broadcast_engine_state(state, image_url=""):
    _broadcast(json.dumps({"type": "engine_state", "data": state, "image_url": image_url}))

def set_accounts_status(connected, configured, accounts=None):
    global ACCOUNTS_STATE
    ACCOUNTS_STATE = {
        "connected": int(connected),
        "configured": int(configured),
        "accounts": list(accounts or []),
    }
    _broadcast(json.dumps({"type": "accounts_status", "data": ACCOUNTS_STATE}))

def _count_media_files(subdir):
    folder = os.path.join(BASE_DIR, "downloads", subdir)
    if not os.path.isdir(folder):
        return 0
    count = 0
    try:
        for name in os.listdir(folder):
            if name.startswith(".") or name.endswith((".part", ".ytdl", ".temp")):
                continue
            if os.path.isfile(os.path.join(folder, name)):
                count += 1
    except Exception:
        pass
    return count

def get_media_stats():
    music_count = _count_media_files("music")
    video_count = _count_media_files("video")
    with _MEDIA_LOCK:
        active = MEDIA_STATE["active"]
        failed = MEDIA_STATE["failed"]
        last_title = MEDIA_STATE["last_title"]
        status = "DOWNLOADING" if active > 0 else MEDIA_STATE["status"]
    return {
        "status": status,
        "active": active,
        "music": music_count,
        "video": video_count,
        "total": music_count + video_count,
        "failed": failed,
        "last_title": last_title,
    }

def update_media_status(status=None, active_delta=0, failed_delta=0, last_title=None):
    with _MEDIA_LOCK:
        MEDIA_STATE["active"] = max(0, MEDIA_STATE["active"] + int(active_delta))
        MEDIA_STATE["failed"] = max(0, MEDIA_STATE["failed"] + int(failed_delta))
        if last_title is not None:
            MEDIA_STATE["last_title"] = str(last_title)[:80]
        if MEDIA_STATE["active"] > 0:
            MEDIA_STATE["status"] = "DOWNLOADING"
        elif status:
            MEDIA_STATE["status"] = str(status).upper()
        else:
            MEDIA_STATE["status"] = "IDLE"
    _broadcast(json.dumps({"type": "media_stats", "data": get_media_stats()}))

def get_cmd_activity():
    with _CMD_LOCK:
        return {
            "status": CMD_ACTIVITY["status"],
            "current": CMD_ACTIVITY["current"],
            "author": CMD_ACTIVITY["author"],
            "time": CMD_ACTIVITY["time"],
            "history": list(CMD_ACTIVITY["history"]),
        }

def record_command_event(command, author="", status="PROCESSING"):
    t_str = get_sf_time_str()
    cmd_str = str(command or "").strip()[:80]
    auth_str = str(author or "").strip()[:24]
    st = str(status or "PROCESSING").upper()
    with _CMD_LOCK:
        CMD_ACTIVITY["status"] = st
        CMD_ACTIVITY["current"] = cmd_str
        CMD_ACTIVITY["author"] = auth_str
        CMD_ACTIVITY["time"] = t_str
        if st == "PROCESSING":
            CMD_ACTIVITY["history"].insert(0, {
                "cmd": cmd_str,
                "author": auth_str,
                "time": t_str,
                "status": "PROCESSING",
            })
            if len(CMD_ACTIVITY["history"]) > 6:
                CMD_ACTIVITY["history"].pop()
        else:
            for item in CMD_ACTIVITY["history"]:
                if item["cmd"] == cmd_str and item["status"] == "PROCESSING":
                    item["status"] = st
                    item["time"] = t_str
                    break
            else:
                CMD_ACTIVITY["history"].insert(0, {
                    "cmd": cmd_str,
                    "author": auth_str,
                    "time": t_str,
                    "status": st,
                })
                if len(CMD_ACTIVITY["history"]) > 6:
                    CMD_ACTIVITY["history"].pop()
    _broadcast(json.dumps({"type": "cmd_activity", "data": get_cmd_activity()}))

def broadcast_balance(coins):
    try:
        config = read_config()
        config["credits_balance"] = str(coins)
        write_config(config)
    except: pass
    _broadcast(json.dumps({"type": "balance_update", "data": str(coins)}))

def _broadcast(message):
    global _loop
    if _loop and WS_CLIENTS:
        try:
            asyncio.run_coroutine_threadsafe(_async_broadcast(message), _loop)
        except Exception:
            pass

async def _async_broadcast(message):
    global WS_CLIENTS
    disconnected = set()
    for ws in WS_CLIENTS.copy():
        try:
            await ws.send(message)
        except Exception:
            disconnected.add(ws)
    if disconnected:
        WS_CLIENTS -= disconnected

async def _ws_handler(websocket):
    global WS_CLIENTS
    WS_CLIENTS.add(websocket)
    add_log("Dashboard client connected. STORM GOD (v5.0.0)")
    add_log("⭐ Support STORMGOD development! Check Premium (/pages/premium.html)")
    try:
        config = read_config()
        await websocket.send(json.dumps({"type": "config", "data": config}))
        await websocket.send(json.dumps({"type": "logs", "data": LOGS[-50:]}))
        await websocket.send(json.dumps({"type": "structured_logs", "data": STRUCTURED_LOGS}))
        await websocket.send(json.dumps({"type": "balance_update", "data": config.get("credits_balance", "0")}))
        await websocket.send(json.dumps({"type": "accounts_status", "data": ACCOUNTS_STATE}))
        await websocket.send(json.dumps({"type": "media_stats", "data": get_media_stats()}))
        await websocket.send(json.dumps({"type": "cmd_activity", "data": get_cmd_activity()}))

        async for message in websocket:
            try:
                msg = json.loads(message)
                msg_type = msg.get("type")

                if msg_type == "update_config":
                    config = read_config()
                    config.update(msg.get("data", {}))
                    write_config(config)
                    add_log(f"Config updated: {list(msg.get('data', {}).keys())}")
                    await _async_broadcast(json.dumps({"type": "config", "data": config}))

                elif msg_type == "trigger_spammer":
                    val = msg.get("enabled", False)
                    config = read_config()
                    config["spam_enabled"] = "true" if val else "false"
                    write_config(config)
                    add_log(f"Spammer toggled: {val}")
                    await _async_broadcast(json.dumps({"type": "config", "data": config}))

                elif msg_type == "clear_history":
                    clear_history()

            except Exception as e:
                print(f"[WS] Message parse error: {e}")
    except Exception as e:
        print(f"[WS] Client error: {e}")
    finally:
        WS_CLIENTS.discard(websocket)

class CustomHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            self.send_response(200)
            self.send_header("Content-type", "text/html; charset=utf-8")
            self.end_headers()
            if os.path.exists(INDEX_FILE):
                with open(INDEX_FILE, "rb") as f:
                    self.wfile.write(f.read())
            else:
                self.wfile.write(b"<h1>STORMGOD Dashboard Index Not Found</h1>")
            return

        if self.path.startswith("/api/suser"):
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(self.path).query)
            scope = (qs.get("scope", ["all"])[0] or "all").strip().lower()
            query = (qs.get("q", [""])[0] or "").strip()

            def _reply_json(code, payload):
                self.send_response(code)
                self.send_header("Content-type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode("utf-8"))

            if not query:
                _reply_json(400, {"ok": False, "error": "Enter a username, display name, or nickname to search."})
                return

            cfg = read_config()
            token = (cfg.get("token") or cfg.get("token2") or "").strip()
            if not token or token == "YOUR_TOKEN_HERE":
                _reply_json(400, {"ok": False, "error": "No Discord token configured in .env, config.txt, or Supabase."})
                return

            try:
                from cogs import suser as suser_cog

                if scope == "all":
                    guilds, status, err = suser_cog._fetch_guilds(token)
                    if status != 200:
                        reason = (
                            "Invalid or expired Discord token (HTTP 401)."
                            if status == 401
                            else f"Could not fetch servers (HTTP {status}): {err}"
                        )
                        _reply_json(502 if status != 401 else 401, {"ok": False, "error": reason})
                        return
                    scan_list = guilds[:suser_cog.MAX_GUILDS_SCAN]
                    raw_hits = []
                    errors = 0
                    for g in scan_list:
                        members, m_status, _ = suser_cog._search_guild_members(token, g["id"], query, limit=25)
                        if m_status == 200 and members:
                            raw_hits.append((g["id"], g["name"], members))
                        elif m_status not in (200, 403, 404):
                            errors += 1
                        time.sleep(0.05)
                    results = suser_cog._merge_matches(raw_hits, query)
                    _reply_json(200, {
                        "ok": True,
                        "query": query,
                        "scope": f"ALL ({len(scan_list)} servers)",
                        "scanned": len(scan_list),
                        "errors": errors,
                        "total": len(results),
                        "results": results,
                    })
                    return

                if not scope.isdigit():
                    _reply_json(400, {"ok": False, "error": f"Invalid server ID '{scope}'. Use a numeric server ID or 'all'."})
                    return

                members, status, err = suser_cog._search_guild_members(token, scope, query, limit=100)
                if status != 200:
                    reason = {
                        401: "Invalid or expired Discord token (HTTP 401).",
                        403: "No permission / not a member of that server.",
                        404: "Server not found.",
                        429: "Rate limited by Discord. Try again shortly.",
                    }.get(status, f"HTTP {status}: {err}")
                    _reply_json(401 if status == 401 else 502, {"ok": False, "error": reason})
                    return

                guild_name = suser_cog._fetch_guild_name(token, scope)
                results = suser_cog._merge_matches([(scope, guild_name, members)], query)
                _reply_json(200, {
                    "ok": True,
                    "query": query,
                    "scope": f"{guild_name} ({scope})",
                    "scanned": 1,
                    "errors": 0,
                    "total": len(results),
                    "results": results,
                })
            except Exception as e:
                _reply_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/cogs"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                from cog_manager import get_cog_manager
                statuses = get_cog_manager().list_status()
                summary = {
                    "total": len(statuses),
                    "loaded": sum(1 for c in statuses if c["status"] == "LOADED"),
                    "disabled": sum(1 for c in statuses if c["status"] == "DISABLED"),
                    "unloaded": sum(1 for c in statuses if c["status"] == "UNLOADED"),
                    "error": sum(1 for c in statuses if c["status"] == "ERROR"),
                    "cogs": statuses,
                }
                self.wfile.write(json.dumps(summary).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"total": 0, "loaded": 0, "disabled": 0, "unloaded": 0, "error": 0, "cogs": [], "msg": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/afk"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                import supabase_db
                cfg = read_config()
                phrases_raw = cfg.get("custom_phrases", "[]")
                try:
                    phrases = json.loads(phrases_raw) if phrases_raw else []
                    if not isinstance(phrases, list):
                        phrases = []
                except Exception:
                    phrases = []
                payload = {
                    "afk_enabled": str(cfg.get("afk_enabled", "false")).lower() == "true",
                    "afk_msg": cfg.get("afk_msg", cfg.get("afk_msg1", "")),
                    "custom_phrases": phrases,
                    "backend": "supabase" if supabase_db.is_enabled() else "local",
                }
                self.wfile.write(json.dumps(payload).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"afk_enabled": False, "afk_msg": "", "custom_phrases": [], "error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/commands"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(get_cmd_activity()).encode("utf-8"))
            return

        if self.path.startswith("/api/saved"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                import supabase_db, sqlite3
                if supabase_db.is_enabled():
                    ok, total, rows = supabase_db.list_saved_messages(limit=80, offset=0)
                    if ok:
                        self.wfile.write(json.dumps({"total": total, "items": rows, "backend": "supabase"}).encode("utf-8"))
                        return
                db_path = os.path.join(BASE_DIR, "data", "saved_messages.db")
                if os.path.exists(db_path):
                    conn = sqlite3.connect(db_path)
                    conn.row_factory = sqlite3.Row
                    total = conn.execute("SELECT COUNT(*) AS c FROM saved_messages").fetchone()["c"]
                    rows = [dict(r) for r in conn.execute("SELECT * FROM saved_messages ORDER BY id DESC LIMIT 80").fetchall()]
                    conn.close()
                    self.wfile.write(json.dumps({"total": total, "items": rows, "backend": "sqlite"}).encode("utf-8"))
                    return
            except Exception as e:
                self.wfile.write(json.dumps({"total": 0, "items": [], "error": str(e)}).encode("utf-8"))
                return
            self.wfile.write(json.dumps({"total": 0, "items": []}).encode("utf-8"))
            return

        if self.path.startswith("/api/media/history"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                from commands.media_engine import get_media_history_rows
                total, rows = get_media_history_rows(media_type=None, limit=80)
                self.wfile.write(json.dumps({"total": total, "items": rows}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"total": 0, "items": [], "error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/likes"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                import supabase_db, sqlite3
                if supabase_db.is_enabled():
                    ok, total, rows = supabase_db.list_liked_media(media_type=None, limit=80, offset=0)
                    if ok:
                        self.wfile.write(json.dumps({"total": total, "items": rows, "backend": "supabase"}).encode("utf-8"))
                        return
                db_path = os.path.join(BASE_DIR, "data", "liked_media.db")
                if os.path.exists(db_path):
                    conn = sqlite3.connect(db_path)
                    conn.row_factory = sqlite3.Row
                    total = conn.execute("SELECT COUNT(*) AS c FROM liked_media").fetchone()["c"]
                    rows = [dict(r) for r in conn.execute("SELECT * FROM liked_media ORDER BY id DESC LIMIT 80").fetchall()]
                    conn.close()
                    self.wfile.write(json.dumps({"total": total, "items": rows, "backend": "sqlite"}).encode("utf-8"))
                    return
            except Exception as e:
                self.wfile.write(json.dumps({"total": 0, "items": [], "error": str(e)}).encode("utf-8"))
                return
            self.wfile.write(json.dumps({"total": 0, "items": []}).encode("utf-8"))
            return

        if self.path.startswith("/api/media"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(get_media_stats()).encode("utf-8"))
            return

        if self.path.startswith("/api/accounts"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(ACCOUNTS_STATE).encode("utf-8"))
            return

        if self.path.startswith("/api/config"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            cfg = read_config()
            self.wfile.write(json.dumps(cfg).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/guilds"):
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(self.path).query)
            token = (qs.get("token", [""])[0] or "").strip()
            if not token:
                cfg = read_config()
                token = (cfg.get("token") or cfg.get("token2") or "").strip()
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            if not token or token == "YOUR_TOKEN_HERE":
                self.wfile.write(json.dumps({"error": "No token provided"}).encode("utf-8"))
                return
            try:
                import requests
                r = requests.get(
                    "https://discord.com/api/v9/users/@me/guilds",
                    headers={"Authorization": token, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=8,
                )
                if r.status_code == 200:
                    self.wfile.write(r.text.encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": f"Discord API error {r.status_code}"}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/channels"):
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(self.path).query)
            guild_id = (qs.get("guild_id", [""])[0] or "").strip()
            token = (qs.get("token", [""])[0] or "").strip()
            if not token:
                cfg = read_config()
                token = (cfg.get("token") or cfg.get("token2") or "").strip()
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            if not guild_id.isdigit() or not token or token == "YOUR_TOKEN_HERE":
                self.wfile.write(json.dumps({"error": "Invalid guild_id or token"}).encode("utf-8"))
                return
            try:
                import requests
                r = requests.get(
                    f"https://discord.com/api/v9/guilds/{guild_id}/channels",
                    headers={"Authorization": token, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=8,
                )
                if r.status_code == 200:
                    self.wfile.write(r.text.encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": f"Discord API error {r.status_code}"}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/user"):
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(self.path).query)
            uid = (qs.get("id", [""])[0] or "").strip()
            cfg = read_config()
            token = (cfg.get("token") or cfg.get("token2") or "").strip()
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            if not uid.isdigit() or not token or token == "YOUR_TOKEN_HERE":
                self.wfile.write(json.dumps({"error": "Invalid user ID or token"}).encode("utf-8"))
                return
            try:
                import requests
                r = requests.get(
                    f"https://discord.com/api/v9/users/{uid}",
                    headers={"Authorization": token, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=8,
                )
                if r.status_code == 200:
                    self.wfile.write(r.text.encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": f"Discord API error {r.status_code}"}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/me"):
            from urllib.parse import parse_qs, urlparse
            query_components = parse_qs(urlparse(self.path).query)
            token = query_components.get("token", [""])[0]
            if not token:
                cfg = read_config()
                token = cfg.get("token", "")

            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            if not token or token == "YOUR_TOKEN_HERE":
                self.wfile.write(json.dumps({"error": "No token provided"}).encode("utf-8"))
                return

            try:
                import requests
                headers = {"Authorization": token, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
                r = requests.get("https://discord.com/api/v9/users/@me", headers=headers, timeout=6)
                if r.status_code == 200:
                    self.wfile.write(r.text.encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": f"Discord API error {r.status_code}"}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/afk"):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                import supabase_db
                data = json.loads(body)
                updates = {}
                if "afk_enabled" in data:
                    updates["afk_enabled"] = "true" if data["afk_enabled"] else "false"
                if "afk_msg" in data:
                    msg_val = str(data["afk_msg"] or "").strip()
                    updates["afk_msg"] = msg_val
                    updates["afk_msg1"] = msg_val
                if "custom_phrases" in data and isinstance(data["custom_phrases"], list):
                    clean = []
                    for item in data["custom_phrases"]:
                        if isinstance(item, dict):
                            p = str(item.get("phrase") or "").strip()
                            r = str(item.get("reply") or "").strip()
                            if p and r:
                                clean.append({"phrase": p, "reply": r})
                    updates["custom_phrases"] = json.dumps(clean)

                # Sync to local config.txt and Supabase storm_config (category='afk')
                write_config(updates)
                sb_ok = supabase_db.is_enabled()
                cfg = read_config()
                _broadcast(json.dumps({"type": "config", "data": cfg}))
                add_log(f"AFK / custom phrases saved ({'Supabase' if sb_ok else 'local'}).")

                self.send_response(200)
                self.send_header("Content-type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "success", "backend": "supabase" if sb_ok else "local"}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/config"):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                data = json.loads(body)
                config = read_config()
                config.update(data)
                write_config(config)
                add_log(f"Config updated via HTTP: {list(data.keys())}")
                _broadcast(json.dumps({"type": "config", "data": config}))
                self.send_response(200)
                self.send_header("Content-type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "success", "config": config}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        self.send_response(404)
        self.end_headers()


def start_server(http_port=8085, ws_port=8086, open_browser=True):
    def run_http():
        try:
            handler = CustomHTTPRequestHandler
            socketserver.ThreadingTCPServer.allow_reuse_address = True
            with socketserver.ThreadingTCPServer(("", http_port), handler) as httpd:
                httpd.daemon_threads = True
                print(f"\033[92m[STORMGOD] HTTP Web Dashboard listening on port {http_port}\033[0m")
                httpd.serve_forever()
        except Exception as e:
            print(f"[STORMGOD] HTTP Server failed: {e}")

    def run_ws():
        nonlocal ws_port
        try:
            import websockets
            global _loop
            _loop = asyncio.new_event_loop()
            asyncio.set_event_loop(_loop)

            async def _serve():
                async with websockets.serve(_ws_handler, "0.0.0.0", ws_port):
                    print(f"\033[92m[STORMGOD] WebSocket Server listening on port {ws_port}\033[0m")
                    await asyncio.Future()

            _loop.run_until_complete(_serve())
        except Exception as e:
            print(f"[STORMGOD] WS Server failed on port {ws_port}: {e}")

    threading.Thread(target=run_http, daemon=True).start()
    threading.Thread(target=run_ws, daemon=True).start()

    if open_browser:
        def open_b():
            time.sleep(1.5)
            try:
                webbrowser.open(f"http://localhost:{http_port}")
            except Exception: pass
        threading.Thread(target=open_b, daemon=True).start()
