import asyncio
import base64
import hashlib
import hmac
import http.server
import json
import os
import queue
import re
import threading
import time
import webbrowser
from urllib.parse import parse_qs, unquote, urlparse
import utils
from utils import is_token_key, normalize_token, read_config, write_config

# SIGNATURE: DEPLOYED_BY_RAYZIEN_SECURE_HASH_8F3B92

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_FILE = os.path.join(BASE_DIR, "pages", "index.html")

WS_CLIENTS = set()
_ACTIVE_WS_PORT = 0
SSE_CLIENTS = set()
_SSE_LOCK = threading.Lock()
LOGS = []
ACCOUNTS_STATE = {"connected": 0, "configured": 0, "accounts": []}
MEDIA_STATE = {"status": "IDLE", "active": 0, "failed": 0, "last_title": ""}
_MEDIA_LOCK = threading.Lock()
CMD_ACTIVITY = {"status": "IDLE", "current": "", "author": "", "time": "", "history": []}
_CMD_LOCK = threading.Lock()
SENT_REPLIES = []
_REPLIES_LOCK = threading.Lock()
ACTIVITY_FEED = []
_ACTIVITY_LOCK = threading.Lock()
HISTORY_FILE = os.path.join(BASE_DIR, "history.json")
_DISCORD_RESP_CACHE = {}  # (tok_hash, cache_key) -> (ts, payload)
_DISCORD_CACHE_LOCK = threading.RLock()
_DISCORD_CACHE_TTL = 45.0
_REST_FAIL_UNTIL = {}      # tok_hash -> expiry timestamp on 401/403
_REST_GUILDS_LAST = {}     # tok_hash -> last REST /users/@me/guilds timestamp
_REST_COOLDOWN_SEC = 60.0
_SNAPSHOT_TTL_SEC = 1800.0


def _tok_cache_id(token):
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()[:16]


def _get_discord_cache(token, cache_key, ttl=_DISCORD_CACHE_TTL):
    k = (_tok_cache_id(token), str(cache_key))
    with _DISCORD_CACHE_LOCK:
        entry = _DISCORD_RESP_CACHE.get(k)
        if entry and (time.time() - entry[0]) < ttl:
            return entry[1]
    return None


def _set_discord_cache(token, cache_key, payload):
    k = (_tok_cache_id(token), str(cache_key))
    with _DISCORD_CACHE_LOCK:
        if len(_DISCORD_RESP_CACHE) > 200:
            oldest = sorted(_DISCORD_RESP_CACHE.items(), key=lambda kv: kv[1][0])[:80]
            for ok, _ in oldest:
                _DISCORD_RESP_CACHE.pop(ok, None)
        _DISCORD_RESP_CACHE[k] = (time.time(), payload)


def _invalidate_discord_cache(token=None):
    utils.clear_discord_rest_state(token)
    with _DISCORD_CACHE_LOCK:
        if token is None:
            _DISCORD_RESP_CACHE.clear()
            _REST_FAIL_UNTIL.clear()
            _REST_GUILDS_LAST.clear()
        else:
            th = _tok_cache_id(token)
            for k in [k for k in _DISCORD_RESP_CACHE if k[0] == th]:
                _DISCORD_RESP_CACHE.pop(k, None)
            _REST_FAIL_UNTIL.pop(th, None)
            _REST_GUILDS_LAST.pop(th, None)


def _snapshot_file(token):
    data_dir = os.path.join(utils.BASE_DIR, "data")
    return os.path.join(data_dir, f"gateway_snapshot_{_tok_cache_id(token)}.json")


def _load_snapshot_bucket(token, max_age=_SNAPSHOT_TTL_SEC):
    path = _snapshot_file(token)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            snap = json.load(f) or {}
        if not isinstance(snap, dict):
            return {}
        if max_age and (time.time() - float(snap.get("ts") or 0.0)) > max_age:
            return {}
        return snap
    except Exception:
        return {}


def _save_snapshot_bucket(token, guilds=None, channels_by_guild=None, user=None):
    path = _snapshot_file(token)
    try:
        with _DISCORD_CACHE_LOCK:
            snap = _load_snapshot_bucket(token, max_age=0) or {}
            snap["ts"] = time.time()
            if isinstance(guilds, list):
                snap["guilds"] = guilds
            if isinstance(user, dict) and user.get("id"):
                snap["user"] = user
            ch_map = snap.get("channels") if isinstance(snap.get("channels"), dict) else {}
            if isinstance(channels_by_guild, dict):
                for gid, clist in channels_by_guild.items():
                    if str(gid) and isinstance(clist, list):
                        ch_map[str(gid)] = clist
            snap["channels"] = ch_map
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(snap, f, ensure_ascii=True)
    except Exception:
        pass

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
_CONFIG_CHANGE_CALLBACK = None
_PRESENCE_UPDATE_CALLBACK = None
_GATEWAY_SEARCH_CALLBACK = None
_GATEWAY_GUILDS_CALLBACK = None
_GATEWAY_CHANNELS_CALLBACK = None
_GATEWAY_USER_CALLBACK = None
_VALID_PRESENCE_STATUSES = ("online", "idle", "dnd", "invisible")


def set_config_change_callback(cb):
    """Registers a callback invoked after config changes via HTTP or WebSocket."""
    global _CONFIG_CHANGE_CALLBACK
    _CONFIG_CHANGE_CALLBACK = cb


def set_presence_update_callback(cb):
    """Registers a callback to push live Gateway presence updates (token, status, custom_text, emoji)."""
    global _PRESENCE_UPDATE_CALLBACK
    _PRESENCE_UPDATE_CALLBACK = cb


def set_gateway_search_callback(cb):
    """Registers a callback returning cached/OP-8 guild members: cb(token, guild_ids, query) -> [(gid, gname, members)]."""
    global _GATEWAY_SEARCH_CALLBACK
    _GATEWAY_SEARCH_CALLBACK = cb


def set_gateway_guilds_callback(cb):
    """Registers a callback returning Gateway READY/cached guilds for a token without REST calls."""
    global _GATEWAY_GUILDS_CALLBACK
    _GATEWAY_GUILDS_CALLBACK = cb


def set_gateway_channels_callback(cb):
    """Registers a callback returning Gateway READY/cached channels for (token, guild_id=None)."""
    global _GATEWAY_CHANNELS_CALLBACK
    _GATEWAY_CHANNELS_CALLBACK = cb


def set_gateway_user_callback(cb):
    """Registers a callback returning self user profile + settings from Gateway READY memory."""
    global _GATEWAY_USER_CALLBACK
    _GATEWAY_USER_CALLBACK = cb


def _is_safe_mode_active(cfg=None):
    runtime_active = (
        any(cb is not None for cb in (_GATEWAY_GUILDS_CALLBACK, _GATEWAY_CHANNELS_CALLBACK, _GATEWAY_USER_CALLBACK, _GATEWAY_SEARCH_CALLBACK))
        or bool(ACCOUNTS_STATE.get("configured"))
    )
    return utils.is_safe_rest_mode(cfg=cfg, runtime_active=runtime_active)


def _gateway_guilds_for_token(token):
    if _GATEWAY_GUILDS_CALLBACK is not None:
        try:
            g = _GATEWAY_GUILDS_CALLBACK(token)
            if isinstance(g, list) and g:
                return g
        except Exception:
            pass
    bot = utils.get_registered_discord_bot(token)
    if bot is not None:
        g = utils.extract_guilds_from_session(getattr(getattr(bot, "gateway", None), "session", None))
        if g:
            return g
    return []


def _gateway_channels_for_token(token, guild_id=None):
    if _GATEWAY_CHANNELS_CALLBACK is not None:
        try:
            c = _GATEWAY_CHANNELS_CALLBACK(token, guild_id)
            if isinstance(c, list) and c:
                return c
        except Exception:
            pass
    bot = utils.get_registered_discord_bot(token)
    if bot is not None:
        c = utils.extract_channels_from_session(getattr(getattr(bot, "gateway", None), "session", None), guild_id=guild_id)
        if c:
            return c
    return []


def _gateway_user_for_token(token):
    if _GATEWAY_USER_CALLBACK is not None:
        try:
            u = _GATEWAY_USER_CALLBACK(token)
            if isinstance(u, dict) and u.get("id"):
                return u
        except Exception:
            pass
    bot = utils.get_registered_discord_bot(token)
    if bot is not None:
        u = utils.extract_user_from_session(getattr(getattr(bot, "gateway", None), "session", None))
        if u and u.get("id"):
            return u
    return {}


def _rest_circuit_blocked(token):
    if utils.is_discord_rest_circuit_open(token):
        return True
    th = _tok_cache_id(token)
    with _DISCORD_CACHE_LOCK:
        until = float(_REST_FAIL_UNTIL.get(th) or 0.0)
    return until > time.time()


def _record_rest_status(token, status_code):
    utils.record_discord_rest_response(token, status_code)
    th = _tok_cache_id(token)
    if status_code in (401, 403):
        with _DISCORD_CACHE_LOCK:
            _REST_FAIL_UNTIL[th] = time.time() + 180.0
    elif status_code == 200:
        with _DISCORD_CACHE_LOCK:
            _REST_FAIL_UNTIL.pop(th, None)


def _notify_config_change(cfg):
    cb = _CONFIG_CHANGE_CALLBACK
    if cb:
        try:
            cb(cfg)
        except Exception as e:
            print(f"[STORMGOD] Config change callback error: {e}")


def _notify_presence_update(token, status, custom_text, emoji=""):
    cb = _PRESENCE_UPDATE_CALLBACK
    if cb:
        try:
            cb(token, status, custom_text, emoji)
        except Exception as e:
            print(f"[STORMGOD] Presence callback error: {e}")


def _normalize_config_updates(data):
    cleaned = {}
    for k, v in (data or {}).items():
        if not isinstance(k, str):
            continue
        clean_k = k.replace("\r", "").replace("\n", "").strip()
        if not clean_k or clean_k.endswith("_configured"):
            continue
        if is_token_key(clean_k):
            cleaned[clean_k] = normalize_token(v if isinstance(v, str) else "")
        elif isinstance(v, (dict, list)):
            cleaned[clean_k] = json.dumps(v)
        else:
            cleaned[clean_k] = v
    return cleaned


def _is_dashboard_authorized(auth_header):
    expected = (os.environ.get("DASHBOARD_PASSWORD") or "").strip()
    if not expected:
        return True
    auth_hdr = (auth_header or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        supplied = auth_hdr[7:].strip()
        return hmac.compare_digest(supplied, expected)
    if auth_hdr.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth_hdr[6:].strip()).decode("utf-8", errors="ignore")
            supplied = decoded.split(":", 1)[1] if ":" in decoded else decoded
            return hmac.compare_digest(supplied, expected)
        except Exception:
            return False
    return False


def _first_configured_token(cfg):
    ordered = sorted(
        (k for k in (cfg or {}) if is_token_key(k)),
        key=lambda k: (0 if k == "token" else 1, int(k[5:]) if k[5:].isdigit() else 999, k),
    )
    for key in ordered:
        tok = normalize_token(cfg.get(key) if isinstance(cfg.get(key), str) else "")
        if tok and tok != "YOUR_TOKEN_HERE":
            return tok
    return ""


def _resolve_request_token(qs, fallback_to_saved=True):
    if "token" in qs:
        return normalize_token(qs.get("token", [""])[0])
    if "slot" in qs:
        slot_str = (qs.get("slot", [""])[0] or "").strip()
        if slot_str.isdigit():
            slot_num = int(slot_str)
            t_key = "token" if slot_num == 1 else f"token{slot_num}"
            cfg = read_config()
            return normalize_token(cfg.get(t_key) if isinstance(cfg.get(t_key), str) else "")
        return ""
    if not fallback_to_saved:
        return ""
    return _first_configured_token(read_config())


def _resolve_token_from_payload(data, fallback_to_saved=True):
    data = data if isinstance(data, dict) else {}
    if isinstance(data.get("token"), str) and normalize_token(data.get("token")):
        return normalize_token(data.get("token"))
    slot_raw = str(data.get("slot") or "").strip()
    if slot_raw.isdigit():
        slot_num = int(slot_raw)
        t_key = "token" if slot_num == 1 else f"token{slot_num}"
        cfg = read_config()
        return normalize_token(cfg.get(t_key) if isinstance(cfg.get(t_key), str) else "")
    if not fallback_to_saved:
        return ""
    return _first_configured_token(read_config())


def _should_redact_tokens():
    return (
        os.environ.get("RENDER", "").strip().lower() == "true"
        or os.environ.get("REDACT_API_TOKENS", "").strip() == "1"
    )


_SECRET_CREDENTIAL_KEYS = ("stt_api_key", "huggingface_token")


def _redact_config_for_client(cfg):
    out = dict(cfg or {})
    redact = _should_redact_tokens()
    for k in list(out.keys()):
        if is_token_key(k):
            tok = normalize_token(out.get(k) if isinstance(out.get(k), str) else "")
            out[f"{k}_configured"] = bool(tok and tok != "YOUR_TOKEN_HERE")
            if redact:
                out[k] = ""
        elif k in _SECRET_CREDENTIAL_KEYS:
            val = str(out.get(k) or "").strip()
            out[f"{k}_configured"] = bool(val)
            if val:
                out[k] = ""
    return out


def _discord_headers(token):
    return utils.discord_api_headers(token)


def _parse_bool_val(val):
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in ("true", "1", "yes", "on")


def _validate_keep_alive_updates(updates):
    if not isinstance(updates, dict) or "keep_alive_url" not in updates:
        return True, ""
    raw_url = str(updates.get("keep_alive_url") or "").strip()
    if not raw_url:
        updates["keep_alive_url"] = ""
        return True, ""
    import awake_engine
    norm_url = awake_engine._normalize_health_url(raw_url)
    if not awake_engine.is_safe_public_url(norm_url):
        return False, "Invalid or unsafe keep_alive_url (public http/https required)."
    updates["keep_alive_url"] = norm_url
    return True, ""


def _format_discord_error(resp):
    detail = ""
    code = None
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            if payload.get("message"):
                detail = str(payload["message"])
            if payload.get("code") not in (None, 0, "0"):
                code = payload.get("code")
    except Exception:
        text = (getattr(resp, "text", "") or "").strip()
        if text:
            detail = text[:160]
    if detail and code is not None:
        return f"Discord API error {resp.status_code}: {detail} (code {code})"
    if detail:
        return f"Discord API error {resp.status_code}: {detail}"
    return f"Discord API error {resp.status_code}"


def _build_avatar_url(uid, avatar_hash):
    uid_str = str(uid or "")
    av = str(avatar_hash or "")
    if uid_str and av:
        ext = "gif" if av.startswith("a_") else "png"
        return f"https://cdn.discordapp.com/avatars/{uid_str}/{av}.{ext}?size=128"
    if uid_str.isdigit():
        return f"https://cdn.discordapp.com/embed/avatars/{(int(uid_str) >> 22) % 6}.png"
    return "https://cdn.discordapp.com/embed/avatars/0.png"


def _build_banner_url(uid, banner_hash):
    uid_str = str(uid or "")
    bn = str(banner_hash or "")
    if uid_str and bn:
        ext = "gif" if bn.startswith("a_") else "png"
        return f"https://cdn.discordapp.com/banners/{uid_str}/{bn}.{ext}?size=600"
    return ""


def _enrich_user_profile(token, user_data, safe_mode=False):
    enriched = dict(user_data or {})
    uid = str(enriched.get("id", ""))

    enriched["avatar_url"] = _build_avatar_url(uid, enriched.get("avatar"))
    if not enriched.get("banner_url"):
        enriched["banner_url"] = _build_banner_url(uid, enriched.get("banner"))

    accent_int = enriched.get("accent_color")
    if not enriched.get("banner_color") and isinstance(accent_int, int):
        enriched["accent_color_hex"] = f"#{accent_int:06x}"
    else:
        enriched["accent_color_hex"] = str(enriched.get("banner_color") or "")

    enriched.setdefault("bio", "")
    enriched.setdefault("presence_status", "online")
    enriched.setdefault("custom_status", None)

    if safe_mode:
        return enriched

    try:
        sr = utils.discord_http_request("GET", "https://discord.com/api/v9/users/@me/settings", token, content_type=None, timeout=4)
        if sr.status_code == 200:
            sdata = sr.json() or {}
            if sdata.get("status") in _VALID_PRESENCE_STATUSES:
                enriched["presence_status"] = sdata["status"]
            if "custom_status" in sdata:
                enriched["custom_status"] = sdata.get("custom_status")
    except Exception:
        pass

    if not enriched.get("bio") and uid.isdigit():
        try:
            pr = utils.discord_http_request(
                "GET",
                f"https://discord.com/api/v9/users/{uid}/profile?with_mutual_guilds=false",
                token,
                content_type=None,
                timeout=4,
            )
            if pr.status_code == 200:
                pdata = pr.json() or {}
                up = pdata.get("user_profile") or {}
                if up.get("bio"):
                    enriched["bio"] = str(up["bio"])
                if not enriched.get("banner_url") and up.get("banner"):
                    enriched["banner_url"] = _build_banner_url(uid, up["banner"])
                if not enriched.get("accent_color_hex") and isinstance(up.get("accent_color"), int):
                    enriched["accent_color_hex"] = f"#{up['accent_color']:06x}"
        except Exception:
            pass

    return enriched

def get_sf_time_str():
    from datetime import datetime, timezone, timedelta
    now_utc = datetime.now(timezone.utc)
    sf_time = now_utc - timedelta(hours=8)
    return sf_time.strftime("%H:%M:%S")

def add_log(msg, record_feed=True):
    global _loop
    t_str = get_sf_time_str()
    log_entry = {"time": t_str, "msg": msg}
    LOGS.append(log_entry)
    if len(LOGS) > 500:
        LOGS.pop(0)
    if record_feed:
        record_activity("SYS", str(msg), status="INFO")
    _broadcast(json.dumps({"type": "log", "data": log_entry}))


def record_activity(kind, summary, detail="", status="INFO"):
    """Records a live engine activity item for the homepage timeline."""
    t_str = get_sf_time_str()
    entry = {
        "kind": str(kind or "SYS").upper()[:12],
        "summary": str(summary or "")[:120],
        "detail": str(detail or "")[:160],
        "status": str(status or "INFO").upper()[:16],
        "time": t_str,
    }
    with _ACTIVITY_LOCK:
        ACTIVITY_FEED.insert(0, entry)
        if len(ACTIVITY_FEED) > 80:
            del ACTIVITY_FEED[80:]
    _broadcast(json.dumps({"type": "activity", "data": get_activity_feed(limit=40)}))
    return entry


def get_activity_feed(limit=40):
    with _ACTIVITY_LOCK:
        return list(ACTIVITY_FEED[:limit])


def record_sent_reply(kind, author_name, author_id, channel_id, guild_id, trigger, prompt_snippet, reply_text, status="SENT"):
    """Records an outbound AFK or Trigger reply for live homepage display."""
    t_str = get_sf_time_str()
    entry = {
        "kind": str(kind or "AFK").upper()[:12],
        "author_name": str(author_name or "Unknown")[:48],
        "author_id": str(author_id or ""),
        "channel_id": str(channel_id or ""),
        "guild_id": str(guild_id or ""),
        "trigger": str(trigger or "")[:48],
        "prompt_snippet": str(prompt_snippet or "").replace("\n", " ")[:140],
        "reply_text": str(reply_text or "").replace("\n", " ")[:200],
        "status": str(status or "SENT").upper()[:16],
        "time": t_str,
    }
    with _REPLIES_LOCK:
        SENT_REPLIES.insert(0, entry)
        if len(SENT_REPLIES) > 60:
            del SENT_REPLIES[60:]
    record_activity(
        entry["kind"],
        f"Replied to @{entry['author_name']} ({entry['trigger'] or 'DM'})",
        entry["reply_text"],
        status=entry["status"],
    )
    _broadcast(json.dumps({"type": "sent_replies", "data": get_sent_replies(limit=40)}))
    return entry


def get_sent_replies(limit=40):
    with _REPLIES_LOCK:
        return list(SENT_REPLIES[:limit])


def clear_sent_replies():
    with _REPLIES_LOCK:
        SENT_REPLIES.clear()
    _broadcast(json.dumps({"type": "sent_replies", "data": []}))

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
    next_state = {
        "connected": int(connected),
        "configured": int(configured),
        "accounts": list(accounts or []),
    }
    if next_state == ACCOUNTS_STATE:
        return
    ACCOUNTS_STATE = next_state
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
        write_config({"credits_balance": str(coins)})
    except Exception:
        pass
    _broadcast(json.dumps({"type": "balance_update", "data": str(coins)}))

def _broadcast(message):
    global _loop
    if _loop and WS_CLIENTS:
        try:
            asyncio.run_coroutine_threadsafe(_async_broadcast(message), _loop)
        except Exception:
            pass
    with _SSE_LOCK:
        queues = list(SSE_CLIENTS)
    for q in queues:
        try:
            q.put_nowait(message)
        except queue.Full:
            pass


def _get_awake_snapshot():
    try:
        import awake_engine
        return awake_engine.AWAKE_MANAGER.status_snapshot()
    except Exception as e:
        return {"enabled": False, "running": False, "error": str(e)}


def _build_state_snapshot():
    cfg = _redact_config_for_client(read_config())
    return {
        "config": cfg,
        "logs": LOGS[-50:],
        "structured_logs": STRUCTURED_LOGS[:200],
        "credits_balance": cfg.get("credits_balance", "0"),
        "accounts": ACCOUNTS_STATE,
        "media": get_media_stats(),
        "cmd_activity": get_cmd_activity(),
        "sent_replies": get_sent_replies(limit=40),
        "activity": get_activity_feed(limit=40),
        "awake": _get_awake_snapshot(),
        "ws_port": _ACTIVE_WS_PORT,
    }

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
    req_hdrs = getattr(getattr(websocket, "request", None), "headers", None)
    if req_hdrs is None:
        req_hdrs = getattr(websocket, "request_headers", {}) or {}
    auth_hdr = ""
    if hasattr(req_hdrs, "get"):
        auth_hdr = req_hdrs.get("Authorization") or req_hdrs.get("authorization") or ""
    if not _is_dashboard_authorized(auth_hdr):
        try:
            await websocket.close(4001, "Unauthorized")
        except Exception:
            pass
        return

    WS_CLIENTS.add(websocket)
    add_log("Dashboard client connected. STORM GOD (v5.0.0)")
    add_log("[*] Support STORMGOD development! Check Premium (/pages/premium.html)")
    try:
        safe_config = _redact_config_for_client(read_config())
        await websocket.send(json.dumps({"type": "config", "data": safe_config}))
        await websocket.send(json.dumps({"type": "logs", "data": LOGS[-50:]}))
        await websocket.send(json.dumps({"type": "structured_logs", "data": STRUCTURED_LOGS}))
        await websocket.send(json.dumps({"type": "balance_update", "data": safe_config.get("credits_balance", "0")}))
        await websocket.send(json.dumps({"type": "accounts_status", "data": ACCOUNTS_STATE}))
        await websocket.send(json.dumps({"type": "media_stats", "data": get_media_stats()}))
        await websocket.send(json.dumps({"type": "cmd_activity", "data": get_cmd_activity()}))
        await websocket.send(json.dumps({"type": "sent_replies", "data": get_sent_replies(limit=40)}))
        await websocket.send(json.dumps({"type": "activity", "data": get_activity_feed(limit=40)}))
        await websocket.send(json.dumps({"type": "awake_status", "data": _get_awake_snapshot()}))

        async for message in websocket:
            try:
                msg = json.loads(message)
                if not isinstance(msg, dict):
                    continue
                msg_type = msg.get("type")

                if msg_type == "update_config":
                    raw_updates = msg.get("data", {})
                    if not isinstance(raw_updates, dict):
                        continue
                    updates = _normalize_config_updates(raw_updates)
                    ok_url, url_err = _validate_keep_alive_updates(updates)
                    if not ok_url:
                        add_log(f"Rejected unsafe keep_alive_url via WS: {url_err}")
                        continue
                    write_config(updates)
                    if any(is_token_key(k) for k in updates):
                        _invalidate_discord_cache()
                        try:
                            from cogs import suser as suser_cog
                            suser_cog.clear_search_caches()
                        except Exception:
                            pass
                    fresh = read_config()
                    safe_fresh = _redact_config_for_client(fresh)
                    add_log(f"Config updated: {list(updates.keys())}")
                    await _async_broadcast(json.dumps({"type": "config", "data": safe_fresh}))
                    if any(is_token_key(k) or k.startswith("token_status") for k in updates):
                        _notify_config_change(fresh)

                elif msg_type == "trigger_spammer":
                    val = msg.get("enabled", False)
                    write_config({"spam_enabled": "true" if val else "false"})
                    safe_fresh = _redact_config_for_client(read_config())
                    add_log(f"Spammer toggled: {val}")
                    await _async_broadcast(json.dumps({"type": "config", "data": safe_fresh}))

                elif msg_type == "clear_history":
                    clear_history()

            except Exception as e:
                print(f"[WS] Message parse error: {e}")
    except Exception as e:
        print(f"[WS] Client error: {e}")
    finally:
        WS_CLIENTS.discard(websocket)

class CustomHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    _ALLOWED_EXACT = {
        "index.html",
        "favicon.ico",
        "site.webmanifest",
        "logo.png",
        "response.png",
    }
    _ALLOWED_PREFIXES = ("pages/", "common/", "assets/", "fonts/")

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("directory", BASE_DIR)
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        pass

    def _send_json(self, code, payload):
        self.send_response(code)
        self.send_header("Content-type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(json.dumps(payload).encode("utf-8"))

    def _clean_path(self):
        return urlparse(self.path).path or "/"

    def _check_dashboard_auth(self):
        auth_hdr = self.headers.get("Authorization") or ""
        ok = _is_dashboard_authorized(auth_hdr)
        if not ok:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="STORMGOD"')
            self.send_header("Content-type", "application/json")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(json.dumps({"error": "Authentication required"}).encode("utf-8"))
        return ok

    def _read_json_body(self, max_bytes=1_048_576):
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        try:
            length = int(raw_len)
        except ValueError:
            return None, 400, "Invalid Content-Length header."
        if length < 0:
            return None, 400, "Invalid negative Content-Length."
        if length > max_bytes:
            return None, 413, f"Request body exceeds limit ({max_bytes} bytes)."
        raw_body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except Exception:
            return None, 400, "Malformed JSON payload."
        if not isinstance(parsed, dict):
            return None, 400, "JSON object expected."
        return parsed, 0, ""

    def _is_allowed_static_path(self):
        raw_path = unquote(self._clean_path()).replace("\\", "/").lstrip("/")
        if not raw_path or raw_path.endswith("/"):
            return False
        parts = [p for p in raw_path.split("/") if p]
        if not parts or any(p.startswith(".") or p in ("..", ".") for p in parts):
            return False
        low = raw_path.lower()
        if not (low in self._ALLOWED_EXACT or any(low.startswith(pref) for pref in self._ALLOWED_PREFIXES)):
            return False
        resolved = os.path.realpath(os.path.join(BASE_DIR, *parts))
        base_real = os.path.realpath(BASE_DIR)
        if not (resolved == base_real or resolved.startswith(base_real + os.sep)):
            return False
        if os.path.isdir(resolved):
            return False
        return True

    def list_directory(self, path):
        self.send_error(403, "Forbidden")
        return None

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def _observe_public_host(self):
        try:
            # Never learn public URL from unauthenticated requests or when DASHBOARD_PASSWORD is unset.
            if not (os.environ.get("DASHBOARD_PASSWORD") or "").strip():
                return
            if not self._is_dashboard_authorized():
                return
            trust_proxy = (
                os.environ.get("RENDER", "").strip().lower() == "true"
                or os.environ.get("TRUST_PROXY_HEADERS", "").strip() == "1"
            )
            host_hdr = (
                (self.headers.get("X-Forwarded-Host") if trust_proxy else None)
                or self.headers.get("Host")
                or ""
            ).split(",", 1)[0].strip()
            proto_hdr = (
                (self.headers.get("X-Forwarded-Proto") if trust_proxy else None)
                or "https"
            ).split(",", 1)[0].strip().lower()
            if host_hdr:
                import awake_engine
                awake_engine.AWAKE_MANAGER.observe_request_host(host_hdr, scheme=proto_hdr or "https")
        except Exception:
            pass

    def do_HEAD(self):
        req_path = self._clean_path()
        if req_path == "/healthz":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            return
        if not self._check_dashboard_auth():
            return
        self._observe_public_host()
        if req_path in ("/", "/index.html"):
            if os.path.exists(INDEX_FILE):
                self.send_response(200)
                self.send_header("Content-type", "text/html; charset=utf-8")
                self.end_headers()
            else:
                self.send_error(404, "Not Found")
            return
        if not self._is_allowed_static_path():
            self.send_error(403, "Forbidden")
            return
        super().do_HEAD()

    def do_GET(self):
        req_path = self._clean_path()
        if req_path == "/healthz":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            if (os.environ.get("DASHBOARD_PASSWORD") or "").strip():
                body = {"status": "ok"}
            else:
                awake_snap = _get_awake_snapshot()
                body = {
                    "status": "ok",
                    "accounts": ACCOUNTS_STATE,
                    "media": get_media_stats(),
                    "awake": {
                        "enabled": awake_snap.get("enabled"),
                        "ping_count": awake_snap.get("ping_count", 0),
                        "last_ping_ok": awake_snap.get("last_ping_ok"),
                        "gateway_restarts": awake_snap.get("gateway_restarts", 0),
                    },
                }
            self.wfile.write(json.dumps(body).encode("utf-8"))
            return

        if not self._check_dashboard_auth():
            return
        self._observe_public_host()

        if req_path == "/api/state":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(json.dumps(_build_state_snapshot()).encode("utf-8"))
            return

        if req_path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            client_q = queue.Queue(maxsize=128)
            with _SSE_LOCK:
                SSE_CLIENTS.add(client_q)
            try:
                snap = _build_state_snapshot()
                init_frames = [
                    {"type": "config", "data": snap["config"]},
                    {"type": "logs", "data": snap["logs"]},
                    {"type": "structured_logs", "data": snap["structured_logs"]},
                    {"type": "balance_update", "data": snap["credits_balance"]},
                    {"type": "accounts_status", "data": snap["accounts"]},
                    {"type": "media_stats", "data": snap["media"]},
                    {"type": "cmd_activity", "data": snap["cmd_activity"]},
                    {"type": "sent_replies", "data": snap["sent_replies"]},
                    {"type": "activity", "data": snap["activity"]},
                    {"type": "awake_status", "data": snap["awake"]},
                ]
                for frame in init_frames:
                    payload = f"data: {json.dumps(frame)}\n\n".encode("utf-8")
                    self.wfile.write(payload)
                self.wfile.flush()

                while True:
                    try:
                        msg = client_q.get(timeout=15.0)
                        self.wfile.write(f"data: {msg}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except Exception:
                pass
            finally:
                with _SSE_LOCK:
                    SSE_CLIENTS.discard(client_q)
            return

        if req_path in ("/", "/index.html"):
            if os.path.exists(INDEX_FILE):
                self.send_response(200)
                self.send_header("Content-type", "text/html; charset=utf-8")
                self.end_headers()
                with open(INDEX_FILE, "rb") as f:
                    self.wfile.write(f.read())
            else:
                self.send_error(404, "Not Found")
            return

        if self.path.startswith("/api/suser/status"):
            qs = parse_qs(urlparse(self.path).query)
            job_id = (qs.get("job_id", [""])[0] or "").strip()
            from cogs import suser as suser_cog
            job = suser_cog.get_search_job(job_id)
            code = 200 if job else 404
            payload = job if job else {"ok": False, "error": "Search job not found."}
            self.send_response(code)
            self.send_header("Content-type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode("utf-8"))
            return

        if self.path.startswith("/api/suser"):
            qs = parse_qs(urlparse(self.path).query)
            scope = (qs.get("scope", ["all"])[0] or "all").strip().lower()
            query = (qs.get("q", [""])[0] or "").strip()
            use_async = (qs.get("async", [""])[0] or qs.get("background", [""])[0] or "").strip().lower() in ("1", "true", "yes")
            force_refresh = (qs.get("refresh", [""])[0] or "").strip().lower() in ("1", "true", "yes")

            def _reply_json(code, payload):
                self.send_response(code)
                self.send_header("Content-type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode("utf-8"))

            if not query:
                _reply_json(400, {"ok": False, "error": "Enter a username, display name, or nickname to search."})
                return

            if scope != "all" and not scope.isdigit():
                _reply_json(400, {"ok": False, "error": f"Invalid server ID '{scope}'. Use a numeric server ID or 'all'."})
                return

            token = _first_configured_token(read_config())
            if not token:
                _reply_json(400, {"ok": False, "error": "No Discord token configured in .env, config.txt, or Supabase."})
                return

            try:
                from cogs import suser as suser_cog

                if use_async:
                    job_snap = suser_cog.start_background_search(
                        token,
                        scope,
                        query,
                        gateway_cb=_GATEWAY_SEARCH_CALLBACK,
                        force_refresh=force_refresh,
                    )
                    _reply_json(200, job_snap)
                    return

                if scope == "all":
                    guilds, status, err = suser_cog._fetch_guilds(token, force_refresh=force_refresh)
                    if status != 200:
                        reason = (
                            "Invalid or expired Discord token (HTTP 401)."
                            if status == 401
                            else f"Could not fetch servers (HTTP {status}): {err}"
                        )
                        _reply_json(502 if status != 401 else 401, {"ok": False, "error": reason})
                        return
                    guild_hits, scanned_n, errors, abort_msg = suser_cog.scan_guilds_gently(
                        token, guilds, query, limit=25, gateway_cb=_GATEWAY_SEARCH_CALLBACK
                    )
                    raw_hits = list(guild_hits)
                    raw_hits.extend(suser_cog._search_relationships_and_dms(token, query, force_refresh=force_refresh))
                    if _GATEWAY_SEARCH_CALLBACK:
                        try:
                            raw_hits.extend(_GATEWAY_SEARCH_CALLBACK(token, [g["id"] for g in guilds[:suser_cog.MAX_GUILDS_SCAN]], query) or [])
                        except Exception:
                            pass
                    results = suser_cog._merge_matches(raw_hits, query)
                    payload = {
                        "ok": True,
                        "query": query,
                        "scope": f"ALL ({scanned_n} servers + contacts)",
                        "scanned": scanned_n,
                        "errors": errors,
                        "total": len(results),
                        "results": results,
                    }
                    if abort_msg:
                        payload["warning"] = abort_msg
                    _reply_json(200, payload)
                    return

                raw_hits = []
                guild_name = suser_cog._fetch_guild_name(token, scope)
                if _GATEWAY_SEARCH_CALLBACK:
                    try:
                        gw_hits = _GATEWAY_SEARCH_CALLBACK(token, [scope], query) or []
                        if gw_hits:
                            raw_hits.extend(gw_hits)
                            guild_name = gw_hits[0][1] or guild_name
                    except Exception:
                        pass
                status, err = 200 if raw_hits else 0, ""
                if not raw_hits:
                    members, status, err = suser_cog._search_guild_members(token, scope, query, limit=100)
                    if status == 200 and members:
                        raw_hits.append((scope, guild_name, members))

                if status != 200 and not raw_hits:
                    reason = {
                        202: "Discord is indexing members for this server (HTTP 202). Retry in ~15 seconds.",
                        401: "Invalid or expired Discord token (HTTP 401).",
                        403: "No permission / server search blocked for this server.",
                        404: "Server not found.",
                        429: "Rate limited by Discord. Try again shortly.",
                    }.get(status, f"HTTP {status}: {err}")
                    resp_code = 202 if status == 202 else (401 if status == 401 else 502)
                    _reply_json(resp_code, {"ok": False, "error": reason})
                    return

                results = suser_cog._merge_matches(raw_hits, query)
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

        if self._clean_path() == "/api/profiles/vault":
            try:
                from cogs import _shared as mod_shared
                saved = mod_shared.list_saved_profiles()
                tracked = mod_shared.list_tracked_profiles()
                changes = mod_shared.list_profile_changes(limit=80)
                self._send_json(200, {"ok": True, "saved": saved, "tracked": tracked, "changes": changes})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/afk"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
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

        if self._clean_path() == "/api/commands/reference":
            try:
                from commands.help_command import get_commands_reference
                cfg = read_config()
                prefix = str(cfg.get("prefix") or ".").strip() or "."
                self._send_json(200, get_commands_reference(prefix=prefix))
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e), "commands": []})
            return

        if self.path.startswith("/api/commands"):
            self._send_json(200, get_cmd_activity())
            return

        if self.path.startswith("/api/replies"):
            self._send_json(200, {"ok": True, "items": get_sent_replies(limit=40)})
            return

        if self.path.startswith("/api/activity"):
            self._send_json(200, {"ok": True, "items": get_activity_feed(limit=60)})
            return

        if self.path.startswith("/api/awake"):
            self._send_json(200, _get_awake_snapshot())
            return

        if self.path.startswith("/api/vc"):
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            tok = _resolve_request_token(qs, fallback_to_saved=False) or None
            try:
                from commands.voice_engine import VOICE_MANAGER
                self._send_json(200, {"ok": True, "sessions": VOICE_MANAGER.status(token=tok)})
            except Exception as e:
                self._send_json(500, {"ok": False, "sessions": [], "error": str(e)})
            return

        if self.path.startswith("/api/saved"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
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

        if self.path.startswith("/api/media/file"):
            import mimetypes
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            media_type = (qs.get("type", ["music"])[0] or "music").strip().lower()
            raw_file = (qs.get("file", [""])[0] or "").strip()
            if media_type not in ("music", "video") or not raw_file:
                self._send_json(400, {"ok": False, "error": "Invalid type or filename."})
                return
            if any(c in raw_file for c in ("\r", "\n", "\x00", "/", "\\")) or raw_file.startswith(".") or raw_file in (".", ".."):
                self._send_json(403, {"ok": False, "error": "Forbidden path."})
                return
            try:
                from commands.media_engine import DOWNLOAD_DIRS
                base_dir = os.path.realpath(DOWNLOAD_DIRS[media_type])
                target_path = os.path.realpath(os.path.join(base_dir, raw_file))
                if not (os.path.normcase(target_path).startswith(os.path.normcase(base_dir) + os.sep) and os.path.isfile(target_path)):
                    self._send_json(404 if os.path.normcase(target_path).startswith(os.path.normcase(base_dir) + os.sep) else 403, {"ok": False, "error": "File not found."})
                    return
                ctype = mimetypes.guess_type(target_path)[0] or "application/octet-stream"
                safe_disp = re.sub(r'[\r\n\x00"]+', "_", os.path.basename(target_path))
                size = os.path.getsize(target_path)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", f'attachment; filename="{safe_disp}"')
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                with open(target_path, "rb") as f:
                    while True:
                        chunk = f.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/media/history"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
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
            self.end_headers()
            self.wfile.write(json.dumps(get_media_stats()).encode("utf-8"))
            return

        if self.path.startswith("/api/accounts"):
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(ACCOUNTS_STATE).encode("utf-8"))
            return

        if req_path == "/api/config":
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            cfg = _redact_config_for_client(read_config())
            self.wfile.write(json.dumps(cfg).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/guilds"):
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            token = _resolve_request_token(qs)
            force_ref = (qs.get("refresh", [""])[0] or "").strip().lower() in ("1", "true")
            force_rest = (qs.get("force_rest", [""])[0] or "").strip().lower() in ("1", "true")
            cache_only = (qs.get("cache_only", [""])[0] or "").strip().lower() in ("1", "true")
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            if not token or token == "YOUR_TOKEN_HERE":
                self.wfile.write(json.dumps({"error": "No token provided"}).encode("utf-8"))
                return

            gw_guilds = _gateway_guilds_for_token(token)
            if gw_guilds:
                _set_discord_cache(token, "guilds", gw_guilds)
                _save_snapshot_bucket(token, guilds=gw_guilds)
                self.wfile.write(json.dumps(gw_guilds).encode("utf-8"))
                return

            if not (force_ref and force_rest):
                cached_guilds = _get_discord_cache(token, "guilds", ttl=900.0)
                if isinstance(cached_guilds, list) and cached_guilds:
                    self.wfile.write(json.dumps(cached_guilds).encode("utf-8"))
                    return
                snap = _load_snapshot_bucket(token)
                if isinstance(snap.get("guilds"), list) and snap["guilds"]:
                    _set_discord_cache(token, "guilds", snap["guilds"])
                    self.wfile.write(json.dumps(snap["guilds"]).encode("utf-8"))
                    return

            if cache_only:
                self.wfile.write(json.dumps([]).encode("utf-8"))
                return

            safe_mode = _is_safe_mode_active()
            if safe_mode and not force_rest:
                self.wfile.write(json.dumps({
                    "error": "Waiting for Discord Gateway READY (Safe Mode active — avoiding raw REST /users/@me/guilds to prevent token reset).",
                    "safe_mode": True,
                }).encode("utf-8"))
                return

            if _rest_circuit_blocked(token):
                self.wfile.write(json.dumps({
                    "error": "REST server fetch paused after Discord returned 401/403 (protecting token). Update token or wait for Gateway READY.",
                    "safe_mode": True,
                }).encode("utf-8"))
                return

            th = _tok_cache_id(token)
            with _DISCORD_CACHE_LOCK:
                last_rest = float(_REST_GUILDS_LAST.get(th) or 0.0)
                if last_rest and (time.time() - last_rest) < _REST_COOLDOWN_SEC:
                    cached_guilds = _get_discord_cache(token, "guilds", ttl=3600.0)
                    if isinstance(cached_guilds, list):
                        self.wfile.write(json.dumps(cached_guilds).encode("utf-8"))
                        return
                    self.wfile.write(json.dumps({
                        "error": f"Server REST cooldown active ({int(_REST_COOLDOWN_SEC - (time.time() - last_rest))}s remaining to protect your token)."
                    }).encode("utf-8"))
                    return
                _REST_GUILDS_LAST[th] = time.time()

            try:
                r = utils.discord_http_request(
                    "GET",
                    "https://discord.com/api/v9/users/@me/guilds",
                    token,
                    content_type=None,
                    timeout=8,
                )
                _record_rest_status(token, getattr(r, "status_code", 0))
                if r.status_code == 200:
                    payload = r.json()
                    if isinstance(payload, list):
                        _set_discord_cache(token, "guilds", payload)
                        _save_snapshot_bucket(token, guilds=payload)
                    self.wfile.write(json.dumps(payload).encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": _format_discord_error(r)}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/all_channels"):
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            token = _resolve_request_token(qs)
            if not token or token == "YOUR_TOKEN_HERE":
                self._send_json(200, {"ok": False, "channels": [], "error": "No token provided"})
                return
            chans = _gateway_channels_for_token(token, guild_id=None)
            if chans:
                by_g = {}
                for ch in chans:
                    by_g.setdefault(str(ch.get("guild_id") or ""), []).append(ch)
                _save_snapshot_bucket(token, channels_by_guild=by_g)
                self._send_json(200, {"ok": True, "source": "gateway", "channels": chans})
                return
            snap = _load_snapshot_bucket(token)
            ch_map = snap.get("channels") if isinstance(snap.get("channels"), dict) else {}
            guilds_by_id = {str(g.get("id")): g.get("name", "") for g in (snap.get("guilds") or []) if isinstance(g, dict)}
            merged = []
            for gid, clist in ch_map.items():
                if isinstance(clist, list):
                    for ch in clist:
                        if isinstance(ch, dict):
                            item = dict(ch)
                            item.setdefault("guild_id", gid)
                            item.setdefault("guild_name", guilds_by_id.get(gid, gid))
                            merged.append(item)
            self._send_json(200, {"ok": True, "source": "cache", "channels": merged})
            return

        if self.path.startswith("/api/discord/channels"):
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            guild_id = (qs.get("guild_id", [""])[0] or "").strip()
            token = _resolve_request_token(qs)
            force_rest = (qs.get("force_rest", [""])[0] or "").strip().lower() in ("1", "true")
            cache_only = (qs.get("cache_only", [""])[0] or "").strip().lower() in ("1", "true")
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            if not guild_id.isdigit() or not token or token == "YOUR_TOKEN_HERE":
                self.wfile.write(json.dumps({"error": "Invalid guild_id or token"}).encode("utf-8"))
                return

            gw_chans = _gateway_channels_for_token(token, guild_id=guild_id)
            if gw_chans:
                _set_discord_cache(token, f"channels:{guild_id}", gw_chans)
                _save_snapshot_bucket(token, channels_by_guild={guild_id: gw_chans})
                self.wfile.write(json.dumps(gw_chans).encode("utf-8"))
                return

            cached_ch = _get_discord_cache(token, f"channels:{guild_id}", ttl=600.0)
            if isinstance(cached_ch, list):
                self.wfile.write(json.dumps(cached_ch).encode("utf-8"))
                return

            snap = _load_snapshot_bucket(token)
            snap_ch = (snap.get("channels") or {}).get(guild_id) if isinstance(snap.get("channels"), dict) else None
            if isinstance(snap_ch, list) and snap_ch:
                _set_discord_cache(token, f"channels:{guild_id}", snap_ch)
                self.wfile.write(json.dumps(snap_ch).encode("utf-8"))
                return

            if cache_only:
                self.wfile.write(json.dumps([]).encode("utf-8"))
                return

            if _is_safe_mode_active() and not force_rest:
                self.wfile.write(json.dumps({
                    "error": "Safe Mode active: channel list waits for Discord Gateway READY cache instead of firing REST.",
                    "safe_mode": True,
                }).encode("utf-8"))
                return

            if _rest_circuit_blocked(token):
                self.wfile.write(json.dumps({"error": "Channel REST paused after Discord 401/403 (protecting token)."}).encode("utf-8"))
                return

            try:
                r = utils.discord_http_request(
                    "GET",
                    f"https://discord.com/api/v9/guilds/{guild_id}/channels",
                    token,
                    content_type=None,
                    timeout=8,
                )
                _record_rest_status(token, getattr(r, "status_code", 0))
                if r.status_code == 200:
                    payload = r.json()
                    if isinstance(payload, list):
                        _set_discord_cache(token, f"channels:{guild_id}", payload)
                        _save_snapshot_bucket(token, channels_by_guild={guild_id: payload})
                    self.wfile.write(json.dumps(payload).encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": _format_discord_error(r)}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/user_profile"):
            from datetime import datetime, timezone
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            uid = (qs.get("id", [""])[0] or "").strip()
            guild_id = (qs.get("guild_id", [""])[0] or "").strip()
            token = _first_configured_token(read_config())

            def _reply_up(code, payload):
                self.send_response(code)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode("utf-8"))

            if not uid.isdigit() or not token:
                _reply_up(400, {"ok": False, "error": "Invalid user ID or missing Discord token."})
                return

            cache_key = f"user_profile:{uid}:{guild_id}"
            cached_up = _get_discord_cache(token, cache_key, ttl=90.0)
            if cached_up is not None:
                _reply_up(200, cached_up)
                return

            if _rest_circuit_blocked(token):
                _reply_up(401, {"ok": False, "error": "Discord API paused after 401/403 (protecting token)."})
                return

            try:
                params = {"with_mutual_guilds": "true"}
                if guild_id.isdigit():
                    params["guild_id"] = guild_id
                pr = utils.discord_http_request(
                    "GET",
                    f"https://discord.com/api/v9/users/{uid}/profile",
                    token,
                    content_type=None,
                    params=params,
                    timeout=8,
                )
                _record_rest_status(token, getattr(pr, "status_code", 0))
                user_obj = {}
                up = {}
                guild_member = {}
                mutual_raw = []
                connected = []

                if pr.status_code == 200:
                    pdata = pr.json() or {}
                    user_obj = pdata.get("user") or {}
                    up = pdata.get("user_profile") or {}
                    guild_member = pdata.get("guild_member") or {}
                    mutual_raw = pdata.get("mutual_guilds") or []
                    connected = pdata.get("connected_accounts") or []
                elif pr.status_code in (401, 403, 429):
                    _reply_up(401 if pr.status_code in (401, 403) else 429, {"ok": False, "error": _format_discord_error(pr)})
                    return
                else:
                    ur = utils.discord_http_request(
                        "GET",
                        f"https://discord.com/api/v9/users/{uid}",
                        token,
                        content_type=None,
                        timeout=8,
                    )
                    _record_rest_status(token, getattr(ur, "status_code", 0))
                    if ur.status_code != 200:
                        _reply_up(401 if ur.status_code in (401, 403) else 502, {"ok": False, "error": _format_discord_error(ur)})
                        return
                    user_obj = ur.json() or {}

                guild_names = {}
                if mutual_raw:
                    gw_g = _gateway_guilds_for_token(token)
                    if gw_g:
                        guild_names = {str(g.get("id")): g.get("name") or str(g.get("id")) for g in gw_g if g.get("id")}
                    else:
                        cached_g = _get_discord_cache(token, "guilds", ttl=900.0)
                        if isinstance(cached_g, list):
                            guild_names = {str(g.get("id")): g.get("name") or str(g.get("id")) for g in cached_g if isinstance(g, dict) and g.get("id")}
                        elif not _is_safe_mode_active() and not _rest_circuit_blocked(token):
                            try:
                                gr = utils.discord_http_request("GET", "https://discord.com/api/v9/users/@me/guilds", token, content_type=None, timeout=6)
                                _record_rest_status(token, getattr(gr, "status_code", 0))
                                if gr.status_code == 200 and isinstance(gr.json(), list):
                                    g_list = gr.json()
                                    _set_discord_cache(token, "guilds", g_list)
                                    guild_names = {str(g.get("id")): g.get("name") or str(g.get("id")) for g in g_list if g.get("id")}
                            except Exception:
                                pass

                mutual_guilds = [
                    {
                        "id": str(mg.get("id", "")),
                        "name": guild_names.get(str(mg.get("id", "")), str(mg.get("id", ""))),
                        "nick": mg.get("nick") or "",
                    }
                    for mg in mutual_raw if isinstance(mg, dict) and mg.get("id")
                ]

                uname = user_obj.get("username") or "unknown"
                disc = user_obj.get("discriminator")
                handle = f"{uname}#{disc}" if disc and disc != "0" else f"@{uname}"
                banner_hash = up.get("banner") or user_obj.get("banner")
                accent_int = up.get("accent_color") if up.get("accent_color") is not None else user_obj.get("accent_color")
                accent_hex = f"#{accent_int:06x}" if isinstance(accent_int, int) else str(user_obj.get("banner_color") or "")

                created_ms = (int(uid) >> 22) + 1420070400000
                created_at = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")

                profile_payload = {
                    "ok": True,
                    "id": uid,
                    "username": uname,
                    "global_name": user_obj.get("global_name") or "",
                    "handle": handle,
                    "bot": bool(user_obj.get("bot")),
                    "avatar_url": _build_avatar_url(uid, user_obj.get("avatar")),
                    "banner_url": _build_banner_url(uid, banner_hash),
                    "accent_color_hex": accent_hex,
                    "bio": up.get("bio") or user_obj.get("bio") or "",
                    "pronouns": up.get("pronouns") or "",
                    "guild_nick": guild_member.get("nick") or "",
                    "created_at": created_at,
                    "mutual_guilds": mutual_guilds,
                    "connected_accounts": [
                        {"type": c.get("type", ""), "name": c.get("name", ""), "verified": bool(c.get("verified"))}
                        for c in connected if isinstance(c, dict)
                    ],
                }
                _set_discord_cache(token, cache_key, profile_payload)
                _reply_up(200, profile_payload)
            except Exception as e:
                _reply_up(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/discord/user"):
            qs = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            uid = (qs.get("id", [""])[0] or "").strip()
            token = _first_configured_token(read_config())
            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            if not uid.isdigit() or not token:
                self.wfile.write(json.dumps({"error": "Invalid user ID or token"}).encode("utf-8"))
                return
            cached_u = _get_discord_cache(token, f"user:{uid}", ttl=120.0)
            if isinstance(cached_u, dict) and cached_u.get("id"):
                self.wfile.write(json.dumps(cached_u).encode("utf-8"))
                return
            if _rest_circuit_blocked(token):
                self.wfile.write(json.dumps({"error": "Discord API paused after 401/403 (protecting token)."}).encode("utf-8"))
                return
            try:
                r = utils.discord_http_request(
                    "GET",
                    f"https://discord.com/api/v9/users/{uid}",
                    token,
                    content_type=None,
                    timeout=8,
                )
                _record_rest_status(token, getattr(r, "status_code", 0))
                if r.status_code == 200:
                    payload = r.json()
                    _set_discord_cache(token, f"user:{uid}", payload)
                    self.wfile.write(json.dumps(payload).encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": _format_discord_error(r)}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/discord/me"):
            query_components = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            token = _resolve_request_token(query_components)
            cache_only = (query_components.get("cache_only", [""])[0] or "").strip().lower() in ("1", "true")

            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()

            if not token or token == "YOUR_TOKEN_HERE":
                self.wfile.write(json.dumps({"error": "No token provided"}).encode("utf-8"))
                return

            gw_user = _gateway_user_for_token(token)
            if gw_user:
                _set_discord_cache(token, "me", gw_user)
                _save_snapshot_bucket(token, user=gw_user)
                self.wfile.write(json.dumps(gw_user).encode("utf-8"))
                return

            safe_mode = _is_safe_mode_active()
            if safe_mode or cache_only:
                cached_me = _get_discord_cache(token, "me", ttl=180.0)
                if isinstance(cached_me, dict) and cached_me.get("id"):
                    self.wfile.write(json.dumps(cached_me).encode("utf-8"))
                    return
                snap_u = _load_snapshot_bucket(token).get("user")
                if isinstance(snap_u, dict) and snap_u.get("id"):
                    _set_discord_cache(token, "me", snap_u)
                    self.wfile.write(json.dumps(snap_u).encode("utf-8"))
                    return
                if cache_only:
                    self.wfile.write(json.dumps({"safe_mode": True, "pending": True}).encode("utf-8"))
                    return

            if _rest_circuit_blocked(token):
                self.wfile.write(json.dumps({"error": "Discord API paused after 401/403 (protecting token)."}).encode("utf-8"))
                return

            try:
                r = utils.discord_http_request("GET", "https://discord.com/api/v9/users/@me", token, content_type=None, timeout=6)
                _record_rest_status(token, getattr(r, "status_code", 0))
                if r.status_code == 200:
                    enriched = _enrich_user_profile(token, r.json(), safe_mode=safe_mode)
                    _set_discord_cache(token, "me", enriched)
                    _save_snapshot_bucket(token, user=enriched)
                    self.wfile.write(json.dumps(enriched).encode("utf-8"))
                else:
                    self.wfile.write(json.dumps({"error": _format_discord_error(r)}).encode("utf-8"))
            except Exception as e:
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if not self._is_allowed_static_path():
            self.send_error(403, "Forbidden")
            return

        super().do_GET()

    def do_POST(self):
        if not self._check_dashboard_auth():
            return
        req_post_path = self._clean_path()
        if req_post_path == "/api/cogs":
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            try:
                from cog_manager import get_cog_manager
                mgr = get_cog_manager()
                action = str(data.get("action") or "").strip().lower()
                cog_name = str(data.get("name") or "").strip().lower()
                cat_name = str(data.get("category") or "").strip().lower()
                if action in ("enable", "disable", "reload"):
                    if not cog_name:
                        self._send_json(400, {"ok": False, "error": "Missing cog name."})
                        return
                    if action == "enable":
                        ok, msg = mgr.enable_cog(cog_name)
                    elif action == "disable":
                        ok, msg = mgr.disable_cog(cog_name)
                    else:
                        ok, msg = mgr.reload_cog(cog_name)
                elif action in ("enable_category", "disable_category"):
                    enable_flag = action == "enable_category"
                    names = data.get("names")
                    if not isinstance(names, list) or not names:
                        statuses_now = mgr.list_status()
                        names = [c["name"] for c in statuses_now if str(c.get("category") or "").lower() == cat_name]
                    res_list = mgr.set_category_enabled([str(n).strip().lower() for n in names if str(n).strip()], enable_flag)
                    ok = all(r.get("ok") for r in res_list) if res_list else True
                    msg = f"{'Enabled' if enable_flag else 'Disabled'} {len(res_list)} cog(s) in {cat_name or 'category'}."
                else:
                    self._send_json(400, {"ok": False, "error": "Invalid action. Use enable, disable, reload, enable_category, or disable_category."})
                    return

                statuses = mgr.list_status()
                summary = {
                    "total": len(statuses),
                    "loaded": sum(1 for c in statuses if c["status"] == "LOADED"),
                    "disabled": sum(1 for c in statuses if c["status"] == "DISABLED"),
                    "unloaded": sum(1 for c in statuses if c["status"] == "UNLOADED"),
                    "error": sum(1 for c in statuses if c["status"] == "ERROR"),
                    "cogs": statuses,
                }
                safe_fresh = _redact_config_for_client(read_config())
                _broadcast(json.dumps({"type": "config", "data": safe_fresh}))
                add_log(f"Cog control ({action}): {msg}", record_feed=True)
                self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "summary": summary, "config": safe_fresh})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if req_post_path == "/api/profiles/save":
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            try:
                from cogs import _shared as mod_shared
                action = str(data.get("action") or "save").strip().lower()
                uid = str(data.get("user_id") or data.get("id") or "").strip()
                if not re.fullmatch(r"\d{15,22}", uid):
                    self._send_json(400, {"ok": False, "error": "Valid numeric Discord user ID required."})
                    return
                if action in ("delete", "unsave", "remove"):
                    deleted = mod_shared.delete_saved_profile(uid)
                    record_activity("PROFILE", f"Removed saved profile {uid}", "", "INFO")
                    self._send_json(200, {"ok": True, "deleted": deleted, "user_id": uid})
                    return
                ok, rec = mod_shared.save_profile_record(data)
                if not ok:
                    self._send_json(400, {"ok": False, "error": rec.get("error", "Save failed")})
                    return
                record_activity("PROFILE", f"Saved profile {rec.get('username') or uid}", uid, "DONE")
                self._send_json(200, {"ok": True, "profile": rec})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if req_post_path == "/api/profiles/track":
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            try:
                from cogs import _shared as mod_shared
                uid = str(data.get("user_id") or data.get("id") or "").strip()
                if not re.fullmatch(r"\d{15,22}", uid):
                    self._send_json(400, {"ok": False, "error": "Valid numeric Discord user ID required."})
                    return
                track = _parse_bool_val(data.get("track", True))
                ok, row = mod_shared.set_track_profile(uid, track=track, snapshot=data)
                if not ok:
                    self._send_json(400, {"ok": False, "error": row.get("error", "Track failed")})
                    return
                record_activity("TRACK", f"{'Tracking' if track else 'Untracked'} profile {uid}", str(row.get("label") or ""), "DONE" if track else "INFO")
                self._send_json(200, {"ok": True, "tracking": bool(track), "profile": row})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/afk"):
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self.send_response(err_code)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": err_msg}).encode("utf-8"))
                return
            try:
                import supabase_db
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
                    try:
                        from commands import utility_commands as _uc
                        _uc.AUTOREPLY_DATA["triggers"] = {it["phrase"].lower(): it["reply"] for it in clean}
                        _uc.save_autoreplies(_uc.AUTOREPLY_DATA)
                    except Exception:
                        pass

                # Sync to local config.txt and Supabase storm_config (category='afk')
                write_config(updates)
                sb_ok = supabase_db.is_enabled()
                cfg = _redact_config_for_client(read_config())
                _broadcast(json.dumps({"type": "config", "data": cfg}))
                add_log(f"AFK / custom phrases saved ({'Supabase' if sb_ok else 'local'}).")

                self.send_response(200)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "success", "backend": "supabase" if sb_ok else "local"}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        if self.path.startswith("/api/awake"):
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            try:
                import awake_engine
                mgr = awake_engine.AWAKE_MANAGER
                updates = {}
                if "awake_enabled" in data:
                    updates["awake_enabled"] = "true" if _parse_bool_val(data["awake_enabled"]) else "false"
                if "awake_prevent_sleep" in data:
                    updates["awake_prevent_sleep"] = "true" if _parse_bool_val(data["awake_prevent_sleep"]) else "false"
                if "awake_interval_sec" in data:
                    clamped = awake_engine._clamp_interval(data.get("awake_interval_sec"))
                    updates["awake_interval_sec"] = str(clamped)
                if "keep_alive_url" in data:
                    raw_url = str(data.get("keep_alive_url") or "").strip()
                    if raw_url:
                        norm_url = awake_engine._normalize_health_url(raw_url)
                        if not awake_engine.is_safe_public_url(norm_url):
                            self._send_json(400, {"ok": False, "error": "Invalid or unsafe keep_alive_url (public http/https required)."})
                            return
                        updates["keep_alive_url"] = norm_url
                    else:
                        updates["keep_alive_url"] = ""

                if updates:
                    write_config(updates)
                    mgr.trigger_wake_cycle()
                    safe_cfg = _redact_config_for_client(read_config())
                    _broadcast(json.dumps({"type": "config", "data": safe_cfg}))

                action = str(data.get("action") or "").strip().lower()
                ping_res = None
                db_res = None
                gw_restarted = None
                if action in ("ping", "ping_http", "ping_all"):
                    ping_res = mgr.ping_http_now()
                    record_activity(
                        "AWAKE",
                        f"HTTP Keep-Alive {'OK' if ping_res.get('ok') else 'Failed'}",
                        ping_res.get("error") or f"{ping_res.get('status_code')} ({ping_res.get('latency_ms')}ms)",
                        "DONE" if ping_res.get("ok") else "ERROR",
                    )
                if action == "ping_all":
                    db_res = mgr.ping_supabase_now()
                if action in ("check_gateway", "ping_all"):
                    gw_restarted = mgr.check_gateway_health()

                snap = mgr.status_snapshot()
                _broadcast(json.dumps({"type": "awake_status", "data": snap}))
                self._send_json(200, {
                    "ok": True,
                    "awake": snap,
                    "ping": ping_res,
                    "supabase": db_res,
                    "gateway_restarted": gw_restarted,
                })
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/discord/profile"):
            def _send_profile_json(code, payload):
                self.send_response(code)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode("utf-8"))

            data, err_code, err_msg = self._read_json_body()
            if err_code:
                _send_profile_json(err_code, {"ok": False, "error": err_msg})
                return

            try:
                import requests
                slot = int(data.get("slot") or 1)
                if slot < 1:
                    _send_profile_json(400, {"ok": False, "error": "Slot must be >= 1."})
                    return
                tok_key = "token" if slot == 1 else f"token{slot}"
                if "token" in data:
                    raw_tok = data.get("token")
                    token = normalize_token(raw_tok if isinstance(raw_tok, str) else "")
                else:
                    cfg = read_config()
                    token = normalize_token(cfg.get(tok_key) if isinstance(cfg.get(tok_key), str) else "")
                if not token or token == "YOUR_TOKEN_HERE":
                    _send_profile_json(400, {"ok": False, "error": "No token configured for this account."})
                    return

                status_val = data.get("status")
                if status_val is not None:
                    status_val = str(status_val).strip().lower()
                    if status_val not in _VALID_PRESENCE_STATUSES:
                        _send_profile_json(400, {"ok": False, "error": f"Invalid status '{status_val}'. Choose online, idle, dnd, or invisible."})
                        return

                custom_provided = "custom_status" in data
                custom_text = str(data.get("custom_status") or "").strip() if custom_provided else None
                custom_emoji = str(data.get("custom_emoji") or "").strip() if custom_provided else ""

                result = {"ok": True}

                if _rest_circuit_blocked(token):
                    _send_profile_json(401, {"ok": False, "error": "Discord API paused after 401/403 (protecting token)."})
                    return

                if status_val is not None or custom_provided:
                    settings_body = {}
                    if status_val is not None:
                        settings_body["status"] = status_val
                    if custom_provided:
                        if custom_text:
                            cs_obj = {"text": custom_text}
                            if custom_emoji:
                                cs_obj["emoji_name"] = custom_emoji
                            settings_body["custom_status"] = cs_obj
                        else:
                            settings_body["custom_status"] = None
                    sr = utils.discord_http_request(
                        "PATCH",
                        "https://discord.com/api/v9/users/@me/settings",
                        token,
                        json=settings_body,
                        timeout=8,
                    )
                    _record_rest_status(token, getattr(sr, "status_code", 0))
                    if sr.status_code != 200:
                        err_code = 401 if sr.status_code == 401 else (400 if sr.status_code == 400 else 502)
                        _send_profile_json(err_code, {"ok": False, "error": _format_discord_error(sr)})
                        return
                    s_resp = sr.json() or {}
                    known_status = s_resp.get("status") or status_val
                    result["status"] = known_status
                    result["custom_status"] = s_resp.get("custom_status")
                    if custom_provided:
                        notify_text = custom_text
                        notify_emoji = custom_emoji
                    else:
                        cs_resp = s_resp.get("custom_status") or {}
                        notify_text = cs_resp.get("text")
                        notify_emoji = cs_resp.get("emoji_name") or ""
                    if known_status:
                        _notify_presence_update(token, known_status, notify_text, notify_emoji)

                if "bio" in data:
                    bio_val = str(data.get("bio") or "")
                    br = utils.discord_http_request(
                        "PATCH",
                        "https://discord.com/api/v9/users/@me/profile",
                        token,
                        json={"bio": bio_val},
                        timeout=8,
                    )
                    if br.status_code in (400, 404, 405):
                        br = utils.discord_http_request(
                            "PATCH",
                            "https://discord.com/api/v9/users/@me",
                            token,
                            json={"bio": bio_val},
                            timeout=8,
                        )
                    _record_rest_status(token, getattr(br, "status_code", 0))
                    if br.status_code != 200:
                        err_code = 401 if br.status_code == 401 else (400 if br.status_code == 400 else 502)
                        _send_profile_json(err_code, {"ok": False, "error": _format_discord_error(br)})
                        return
                    result["bio"] = (br.json() or {}).get("bio", bio_val)

                add_log(f"Updated Discord profile/status for Account #{slot}.")
                _invalidate_discord_cache(token)
                _send_profile_json(200, result)
            except Exception as e:
                _send_profile_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/history/clear"):
            clear_history()
            self._send_json(200, {"ok": True})
            return

        if self.path.startswith("/api/replies/clear"):
            clear_sent_replies()
            self._send_json(200, {"ok": True})
            return

        if self.path.startswith("/api/media/extract"):
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            target = str(data.get("target") or data.get("url") or "").strip()
            if not target:
                self._send_json(400, {"ok": False, "error": "Provide a URL or search query."})
                return
            try:
                from commands.media_engine import is_url, perform_media_search
                from commands.music_command import extract_audio_info
                if is_url(target):
                    from cogs.extract import extract_videos_from_url
                    ex = extract_videos_from_url(target)
                    items = []
                    for s in (ex.get("items") or []):
                        stream_u = s.get("url") or s.get("dl_target") or ""
                        if not stream_u:
                            continue
                        items.append({
                            "title": ex.get("title") or s.get("label") or target,
                            "url": stream_u,
                            "kind": s.get("kind") or "stream",
                            "quality": s.get("quality") or "auto",
                            "source": ex.get("source") or "Web",
                            "referer": target,
                        })
                    if not items:
                        aud = extract_audio_info(target, quality="high")
                        if aud and aud.get("audio_url"):
                            items.append({
                                "title": aud.get("title") or target,
                                "url": aud["audio_url"],
                                "kind": f"audio/{aud.get('ext', 'm4a')}",
                                "quality": aud.get("quality_label") or "high",
                                "source": aud.get("source") or "Web",
                                "referer": target,
                            })
                    record_activity("EXTRACT", f"Extracted {len(items)} stream(s)", target[:120], "DONE" if items else "EMPTY")
                    self._send_json(200, {"ok": bool(items), "title": ex.get("title") or target, "items": items, "error": ex.get("error", "") if not items else ""})
                else:
                    results, _, src = perform_media_search(target, max_results=6)
                    record_activity("EXTRACT", f"Found {len(results)} result(s) for '{target}'", src, "DONE")
                    self._send_json(200, {"ok": bool(results), "title": target, "source": src, "items": results, "error": "" if results else "No results found."})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/media/download"):
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            target = str(data.get("target") or data.get("url") or "").strip()
            media_type = str(data.get("media_type") or "music").strip().lower()
            quality = str(data.get("quality") or ("high" if media_type == "music" else "720p")).strip()
            referer = str(data.get("referer") or "").strip()
            if media_type not in ("music", "video") or not target:
                self._send_json(400, {"ok": False, "error": "Provide target and media_type (music|video)."})
                return
            active_inc = False
            try:
                from urllib.parse import quote_plus as _url_quote_plus
                from commands.media_engine import download_media, record_download_history
                update_media_status(status="DOWNLOADING", active_delta=1, last_title=target[:60])
                active_inc = True
                res = download_media(target, media_type=media_type, quality=quality, referer=referer)
                update_media_status(status="ERROR" if not res.get("ok") else "IDLE", active_delta=-1, failed_delta=0 if res.get("ok") else 1, last_title=(res.get("title") or target)[:60])
                active_inc = False
                if not res.get("ok"):
                    record_activity("MEDIA", f"{media_type} download failed", res.get("error", ""), "ERROR")
                    self._send_json(422, {"ok": False, "error": res.get("error") or "Download failed."})
                    return
                record_download_history(media_type, res, channel_id="web")
                rel_dl = f"/api/media/file?type={media_type}&file={_url_quote_plus(res['filename'])}"
                record_activity("MEDIA", f"Downloaded {media_type}: {res.get('title', '')}", res.get("size_str", ""), "DONE")
                self._send_json(200, {
                    "ok": True,
                    "title": res.get("title"),
                    "filename": res.get("filename"),
                    "media_type": media_type,
                    "size_str": res.get("size_str"),
                    "duration_str": res.get("duration_str"),
                    "source": res.get("source"),
                    "download_url": rel_dl,
                })
            except Exception as e:
                if active_inc:
                    update_media_status(status="ERROR", active_delta=-1, failed_delta=1)
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/media/voice"):
            import tempfile
            data, err_code, err_msg = self._read_json_body(max_bytes=16_000_000)
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            token = _resolve_token_from_payload(data)
            channel_id = str(data.get("channel_id") or "").strip()
            target = str(data.get("target") or data.get("query") or "").strip()
            audio_b64 = str(data.get("audio_b64") or "").strip()
            filename = str(data.get("filename") or "recording.webm").strip()
            reply_id = str(data.get("reply_to_message_id") or "").strip() or None
            if not token or not channel_id.isdigit():
                self._send_json(400, {"ok": False, "error": "Configured Discord token and numeric channel_id are required."})
                return
            try:
                from commands import voice_engine
                if audio_b64:
                    import binascii
                    if "," in audio_b64 and audio_b64.startswith("data:"):
                        audio_b64 = audio_b64.split(",", 1)[1]
                    try:
                        raw_bytes = base64.b64decode(audio_b64, validate=True)
                    except (binascii.Error, ValueError):
                        self._send_json(400, {"ok": False, "error": "Invalid base64 audio payload."})
                        return
                    ext = os.path.splitext(filename)[1] or ".webm"
                    if not re.match(r"^\.[A-Za-z0-9]{1,8}$", ext):
                        ext = ".webm"
                    tmp_in = None
                    tmp_ogg = None
                    try:
                        with tempfile.NamedTemporaryFile(dir=BASE_DIR, prefix=".vin_", suffix=ext, delete=False) as tf:
                            tf.write(raw_bytes)
                            tmp_in = tf.name
                        tmp_ogg = tmp_in + ".ogg"
                        built = voice_engine.build_ogg_voice_message(tmp_in, out_ogg_path=tmp_ogg)
                        if not built.get("ok"):
                            self._send_json(422, {"ok": False, "error": built.get("error") or "Audio conversion failed."})
                            return
                        up = utils.send_voice_message_to_discord(
                            token, channel_id, tmp_ogg, built["duration_secs"], built["waveform"], reply_to_message_id=reply_id
                        )
                        up["title"] = os.path.basename(filename)
                        up["duration_secs"] = built["duration_secs"]
                        record_activity(
                            "VOICE",
                            f"{'Sent' if up.get('ok') else 'Failed'} Voice Message ({up['title']})",
                            f"ch:{channel_id} ({up['duration_secs']:.1f}s)" if up.get("ok") else up.get("error", ""),
                            "DONE" if up.get("ok") else "ERROR",
                        )
                        self._send_json(200 if up.get("ok") else 502, up)
                    finally:
                        for p in (tmp_in, tmp_ogg):
                            if p and os.path.exists(p):
                                try:
                                    os.remove(p)
                                except OSError:
                                    pass
                    return

                if not target:
                    self._send_json(400, {"ok": False, "error": "Provide a song query/URL or uploaded audio file."})
                    return
                res = voice_engine.send_voice_message_from_source(token, channel_id, target, reply_to_message_id=reply_id)
                record_activity(
                    "VOICE",
                    f"{'Sent' if res.get('ok') else 'Failed'} Voice Message ({res.get('title', target)})",
                    f"ch:{channel_id}" if res.get("ok") else res.get("error", ""),
                    "DONE" if res.get("ok") else "ERROR",
                )
                self._send_json(200 if res.get("ok") else 422, res)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/vc"):
            data, err_code, err_msg = self._read_json_body()
            if err_code:
                self._send_json(err_code, {"ok": False, "error": err_msg})
                return
            token = _resolve_token_from_payload(data)
            action = str(data.get("action") or "status").strip().lower()
            channel_id = str(data.get("channel_id") or "").strip() or None
            guild_id = str(data.get("guild_id") or "").strip() or None
            query = str(data.get("query") or data.get("target") or "").strip()
            if not token:
                self._send_json(400, {"ok": False, "error": "Missing Discord token."})
                return
            try:
                from commands.voice_engine import VOICE_MANAGER
                if action == "join":
                    sess, err = VOICE_MANAGER.join_vc(token, channel_id=channel_id, guild_id=guild_id)
                    if not sess:
                        record_activity("VC", "VC Join failed", err, "ERROR")
                        self._send_json(422, {"ok": False, "error": err})
                        return
                    snap = sess.status_snapshot()
                    record_activity("VC", f"Joined VC ch:{snap.get('channel_id')}", f"DAVE v{snap.get('dave_version')}", "DONE")
                    self._send_json(200, {"ok": True, "session": snap})
                    return
                if action == "play":
                    if not query:
                        self._send_json(400, {"ok": False, "error": "Provide a song name or URL to play."})
                        return
                    res = VOICE_MANAGER.play_in_vc(token, query, channel_id=channel_id, guild_id=guild_id)
                    record_activity("VC", f"VC Play: {query[:60]}", res.get("error") or f"ch:{res.get('channel_id', '')}", "DONE" if res.get("ok") else "ERROR")
                    self._send_json(200 if res.get("ok") else 422, res)
                    return
                if action == "stop":
                    n = VOICE_MANAGER.stop_playback(token, guild_id=guild_id)
                    record_activity("VC", "Stopped VC playback", f"{n} session(s)", "DONE")
                    self._send_json(200, {"ok": True, "stopped": n})
                    return
                if action == "skip":
                    n = VOICE_MANAGER.skip_track(token, guild_id=guild_id)
                    record_activity("VC", "Skipped VC track", f"{n} session(s)", "DONE")
                    self._send_json(200, {"ok": True, "skipped": n})
                    return
                if action == "leave":
                    n = VOICE_MANAGER.leave_vc(token, guild_id=guild_id)
                    record_activity("VC", "Disconnected from VC", f"{n} session(s)", "DONE")
                    self._send_json(200, {"ok": True, "left": n})
                    return
                self._send_json(200, {"ok": True, "sessions": VOICE_MANAGER.status(token=token)})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if self.path.startswith("/api/config"):
            raw_json, err_code, err_msg = self._read_json_body()
            if err_code:
                self.send_response(err_code)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": err_msg}).encode("utf-8"))
                return
            try:
                data = _normalize_config_updates(raw_json)
                ok_url, url_err = _validate_keep_alive_updates(data)
                if not ok_url:
                    self._send_json(400, {"error": url_err})
                    return
                write_config(data)
                if any(is_token_key(k) for k in data):
                    _invalidate_discord_cache()
                    try:
                        from cogs import suser as suser_cog
                        suser_cog.clear_search_caches()
                    except Exception:
                        pass
                fresh = read_config()
                safe_fresh = _redact_config_for_client(fresh)
                add_log(f"Config updated via HTTP: {list(data.keys())}")
                _broadcast(json.dumps({"type": "config", "data": safe_fresh}))
                if any(is_token_key(k) or k.startswith("token_status") for k in data):
                    _notify_config_change(fresh)
                self.send_response(200)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "success", "config": safe_fresh}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        self.send_response(404)
        self.end_headers()


class _StormThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


def start_server(http_port=8085, ws_port=8086, open_browser=True):
    http_ready = threading.Event()
    bind_err = [None]

    def run_http():
        try:
            with _StormThreadingHTTPServer(("", http_port), CustomHTTPRequestHandler) as httpd:
                print(f"\033[92m[STORMGOD] HTTP Web Dashboard listening on port {http_port}\033[0m")
                http_ready.set()
                httpd.serve_forever()
        except Exception as e:
            bind_err[0] = e
            print(f"[STORMGOD] HTTP Server failed: {e}")
            http_ready.set()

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
    http_ready.wait(timeout=5.0)
    if bind_err[0] is not None:
        raise RuntimeError(f"HTTP Server failed to bind port {http_port}: {bind_err[0]}")

    global _ACTIVE_WS_PORT
    has_ws = bool(ws_port and int(ws_port) > 0 and int(ws_port) != int(http_port))
    _ACTIVE_WS_PORT = int(ws_port) if has_ws else 0
    if has_ws:
        threading.Thread(target=run_ws, daemon=True).start()

    if open_browser:
        def open_b():
            time.sleep(1.5)
            try:
                webbrowser.open(f"http://localhost:{http_port}")
            except Exception: pass
        threading.Thread(target=open_b, daemon=True).start()
