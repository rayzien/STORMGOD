from collections.abc import Mapping
import base64
import hashlib
import json
import os
import tempfile
import threading
import time
from dotenv import load_dotenv

load_dotenv()

PROJECT_NAME = os.getenv("PROJECT_NAME", "STORMGOD")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = None
_CONFIG_LOCK = threading.RLock()
_DISCUM_PATCHED = False

DISCORD_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_DISCORD_BUILD_NUM = 365800
DEFAULT_REST_CIRCUIT_SEC = 180.0
_CLIENT_REGISTRY_LOCK = threading.RLock()
_REGISTERED_BOTS = {}  # sha256(token)[:16] -> bot instance
_REST_COOLDOWN_UNTIL = {}  # token_hash -> epoch timestamp
_REST_CIRCUIT_UNTIL = {}   # token_hash -> epoch timestamp
_REST_LAST_REQ_TS = {}     # token_hash -> last monotonic timestamp

_CHANNEL_TYPE_NAME_MAP = {
    "guild_text": 0,
    "text": 0,
    "dm": 1,
    "guild_voice": 2,
    "voice": 2,
    "group_dm": 3,
    "guild_category": 4,
    "category": 4,
    "guild_news": 5,
    "news": 5,
    "guild_store": 6,
    "guild_news_thread": 10,
    "guild_public_thread": 11,
    "guild_private_thread": 12,
    "guild_stage_voice": 13,
    "stage_voice": 13,
    "guild_directory": 14,
    "guild_forum": 15,
    "guild_media": 16,
}


def _token_hash(token):
    return hashlib.sha256(normalize_token(token).encode("utf-8")).hexdigest()[:16]


def clear_discord_rest_state(token=None):
    """Clears global REST cooldown and 401/403 circuit-breaker state for a token (or all tokens)."""
    with _CLIENT_REGISTRY_LOCK:
        if token is None:
            _REST_COOLDOWN_UNTIL.clear()
            _REST_CIRCUIT_UNTIL.clear()
            _REST_LAST_REQ_TS.clear()
            return
        key = _token_hash(token)
        _REST_COOLDOWN_UNTIL.pop(key, None)
        _REST_CIRCUIT_UNTIL.pop(key, None)
        _REST_LAST_REQ_TS.pop(key, None)


def get_discord_rest_cooldown(token):
    """Returns remaining seconds before REST requests for this token should resume after 429/rate limit."""
    tok = normalize_token(token)
    if not tok:
        return 0.0
    key = _token_hash(tok)
    with _CLIENT_REGISTRY_LOCK:
        until = float(_REST_COOLDOWN_UNTIL.get(key) or 0.0)
    return max(0.0, until - time.time())


def is_discord_rest_circuit_open(token):
    """Returns True while a token is temporarily paused after receiving HTTP 401/403."""
    tok = normalize_token(token)
    if not tok:
        return False
    key = _token_hash(tok)
    with _CLIENT_REGISTRY_LOCK:
        until = float(_REST_CIRCUIT_UNTIL.get(key) or 0.0)
    return until > time.time()


def record_discord_rest_response(token, status_code, headers=None, json_data=None):
    """Records HTTP 401/403 circuit breaks and 429/X-RateLimit-Reset-After cooldown windows per token."""
    tok = normalize_token(token)
    if not tok:
        return
    key = _token_hash(tok)
    now = time.time()
    code = int(status_code or 0)
    with _CLIENT_REGISTRY_LOCK:
        if code in (401, 403):
            _REST_CIRCUIT_UNTIL[key] = now + DEFAULT_REST_CIRCUIT_SEC
            return
        if code in (200, 201, 204):
            _REST_CIRCUIT_UNTIL.pop(key, None)
        if code == 429:
            retry_s = 1.5
            try:
                if isinstance(json_data, Mapping) and json_data.get("retry_after") is not None:
                    retry_s = float(json_data.get("retry_after"))
                elif isinstance(headers, Mapping):
                    hdr_ra = headers.get("Retry-After") or headers.get("retry-after") or headers.get("X-RateLimit-Reset-After")
                    if hdr_ra is not None:
                        retry_s = float(hdr_ra)
            except Exception:
                retry_s = 1.5
            retry_s = min(60.0, max(0.05, retry_s))
            _REST_COOLDOWN_UNTIL[key] = max(float(_REST_COOLDOWN_UNTIL.get(key) or 0.0), now + retry_s)
            return
        if isinstance(headers, Mapping):
            rem = headers.get("X-RateLimit-Remaining")
            if rem is not None and str(rem).strip() == "0":
                try:
                    rst = float(headers.get("X-RateLimit-Reset-After") or 1.0)
                except Exception:
                    rst = 1.0
                rst = min(15.0, max(0.1, rst))
                _REST_COOLDOWN_UNTIL[key] = max(float(_REST_COOLDOWN_UNTIL.get(key) or 0.0), now + rst)


def _make_synthetic_rest_response(status_code, message, retry_after=0.0):
    from types import SimpleNamespace
    payload = {"message": message}
    if retry_after > 0:
        payload["retry_after"] = round(float(retry_after), 3)
    return SimpleNamespace(
        status_code=int(status_code),
        headers={"Content-Type": "application/json"},
        text=json.dumps(payload),
        json=lambda p=payload: dict(p),
    )


def register_discord_client(token, bot):
    """Associates an active discum/Gateway client and its requests Session with a user token."""
    tok = normalize_token(token)
    if not tok or bot is None:
        return
    with _CLIENT_REGISTRY_LOCK:
        _REGISTERED_BOTS[_token_hash(tok)] = bot
    clear_discord_rest_state(tok)


def unregister_discord_client(token, bot=None):
    """Removes a registered client for a token (only if it matches bot when provided)."""
    tok = normalize_token(token)
    if not tok:
        return
    key = _token_hash(tok)
    with _CLIENT_REGISTRY_LOCK:
        cur = _REGISTERED_BOTS.get(key)
        if cur is not None and (bot is None or cur is bot):
            _REGISTERED_BOTS.pop(key, None)


def get_registered_discord_bot(token):
    """Returns the registered live bot/Gateway client for a token, or None."""
    tok = normalize_token(token)
    if not tok:
        return None
    with _CLIENT_REGISTRY_LOCK:
        return _REGISTERED_BOTS.get(_token_hash(tok))


def is_safe_rest_mode(cfg=None, runtime_active=False):
    """Returns True when Gateway-first / low-REST protection should avoid REST scraping endpoints."""
    config = cfg if isinstance(cfg, Mapping) else read_config()
    raw = str(config.get("safe_rest_mode", "") or "").strip().lower()
    if raw in ("false", "0", "no", "off"):
        return False
    if raw in ("true", "1", "yes", "on"):
        return True
    return bool(runtime_active)


def _normalize_channel_type(raw_type):
    if isinstance(raw_type, int):
        return raw_type
    s = str(raw_type or "").strip()
    if s.isdigit():
        return int(s)
    low = s.lower()
    if low in _CHANNEL_TYPE_NAME_MAP:
        return _CHANNEL_TYPE_NAME_MAP[low]
    if low.startswith("type_") and low[5:].isdigit():
        return int(low[5:])
    return 0


def _session_settings_maps(session_obj):
    if session_obj is None:
        return {}, {}
    sr = getattr(session_obj, "settings_ready", None)
    if isinstance(sr, dict) and sr:
        srs = getattr(session_obj, "settings_ready_supp", None)
        return sr, (srs if isinstance(srs, dict) else {})
    # Fallback for simple test doubles exposing properties directly
    out = {}
    for attr in ("user", "guilds", "relationships", "userSettings", "DMs"):
        try:
            val = getattr(session_obj, attr, None)
            key = {"userSettings": "user_settings", "DMs": "private_channels"}.get(attr, attr)
            if isinstance(val, dict):
                out[key] = val
        except Exception:
            pass
    return out, {}


def extract_guilds_from_session(session_obj):
    """Extracts REST-compatible guild summaries from an active Gateway session without HTTP calls."""
    sr, _ = _session_settings_maps(session_obj)
    raw_guilds = sr.get("guilds")
    if isinstance(raw_guilds, list):
        items = raw_guilds
    elif isinstance(raw_guilds, dict):
        items = list(raw_guilds.values())
    else:
        return []
    out = []
    for g in items:
        if not isinstance(g, dict) or g.get("removed") or g.get("unavailable"):
            continue
        props = g.get("properties") if isinstance(g.get("properties"), dict) else {}
        gid = str(g.get("id") or props.get("id") or "").strip()
        if not gid:
            continue
        name = str(g.get("name") or props.get("name") or f"Server {gid}")
        icon = g.get("icon") if g.get("icon") is not None else props.get("icon")
        emojis_raw = g.get("emojis") or {}
        if isinstance(emojis_raw, dict):
            emojis_list = [e for e in emojis_raw.values() if isinstance(e, dict)]
        elif isinstance(emojis_raw, list):
            emojis_list = [e for e in emojis_raw if isinstance(e, dict)]
        else:
            emojis_list = []
        out.append({
            "id": gid,
            "name": name,
            "icon": icon,
            "owner_id": str(g.get("owner_id") or props.get("owner_id") or ""),
            "member_count": int(g.get("member_count") or 0),
            "vanity_url_code": g.get("vanity_url_code") or props.get("vanity_url_code"),
            "emojis": emojis_list,
            "source": "gateway",
        })
    return out


def extract_channels_from_session(session_obj, guild_id=None):
    """Extracts REST-compatible channel dicts from a Gateway session (converting discum string types)."""
    sr, _ = _session_settings_maps(session_obj)
    raw_guilds = sr.get("guilds")
    if not isinstance(raw_guilds, (dict, list)):
        return []
    guild_objs = raw_guilds.values() if isinstance(raw_guilds, dict) else raw_guilds
    target_gid = str(guild_id or "").strip()
    out = []
    for g in guild_objs:
        if not isinstance(g, dict) or g.get("removed") or g.get("unavailable"):
            continue
        props = g.get("properties") if isinstance(g.get("properties"), dict) else {}
        gid = str(g.get("id") or props.get("id") or "").strip()
        if not gid or (target_gid and gid != target_gid):
            continue
        gname = str(g.get("name") or props.get("name") or f"Server {gid}")
        raw_ch = g.get("channels") or {}
        ch_items = raw_ch.values() if isinstance(raw_ch, dict) else (raw_ch if isinstance(raw_ch, list) else [])
        for c in ch_items:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "").strip()
            if not cid:
                continue
            out.append({
                "id": cid,
                "guild_id": gid,
                "guild_name": gname,
                "name": str(c.get("name") or cid),
                "type": _normalize_channel_type(c.get("type")),
                "position": int(c.get("position") or 0),
                "parent_id": str(c.get("parent_id") or "") or None,
                "topic": c.get("topic") or "",
                "source": "gateway",
            })
    out.sort(key=lambda c: (str(c.get("guild_name") or "").lower(), int(c.get("position") or 0), str(c.get("name") or "").lower()))
    return out


def extract_user_from_session(session_obj):
    """Extracts /api/discord/me compatible self user profile from an active Gateway session."""
    sr, _ = _session_settings_maps(session_obj)
    user = sr.get("user")
    if not isinstance(user, dict) or not user.get("id"):
        return {}
    uid = str(user.get("id"))
    us = sr.get("user_settings") if isinstance(sr.get("user_settings"), dict) else {}
    av = str(user.get("avatar") or "")
    bn = str(user.get("banner") or "")
    accent_int = user.get("accent_color")
    avatar_url = (
        f"https://cdn.discordapp.com/avatars/{uid}/{av}.{'gif' if av.startswith('a_') else 'png'}?size=128"
        if av else f"https://cdn.discordapp.com/embed/avatars/{(int(uid) >> 22) % 6 if uid.isdigit() else 0}.png"
    )
    banner_url = f"https://cdn.discordapp.com/banners/{uid}/{bn}.{'gif' if bn.startswith('a_') else 'png'}?size=600" if bn else ""
    out = dict(user)
    out["id"] = uid
    out["avatar_url"] = avatar_url
    out["banner_url"] = banner_url
    out["accent_color_hex"] = f"#{accent_int:06x}" if isinstance(accent_int, int) else str(user.get("banner_color") or "")
    out["bio"] = str(user.get("bio") or "")
    status_val = str(us.get("status") or "online").lower()
    out["presence_status"] = status_val if status_val in ("online", "idle", "dnd", "invisible") else "online"
    out["custom_status"] = us.get("custom_status") if "custom_status" in us else None
    out["source"] = "gateway"
    return out


def extract_contacts_from_session(session_obj):
    """Extracts (relationships_list, dm_channels_list) from Gateway session memory."""
    sr, _ = _session_settings_maps(session_obj)
    raw_rels = sr.get("relationships") or {}
    rel_items = raw_rels.values() if isinstance(raw_rels, dict) else (raw_rels if isinstance(raw_rels, list) else [])
    rels = []
    for r in rel_items:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        user_obj = r.get("user") if isinstance(r.get("user"), dict) else {
            "id": str(r.get("id")),
            "username": r.get("username") or "",
            "global_name": r.get("global_name") or "",
            "avatar": r.get("avatar"),
        }
        rels.append({"id": str(r.get("id")), "type": r.get("type", 1), "user": user_obj})

    raw_dms = sr.get("private_channels") or {}
    dm_items = raw_dms.values() if isinstance(raw_dms, dict) else (raw_dms if isinstance(raw_dms, list) else [])
    dms = []
    for dm in dm_items:
        if not isinstance(dm, dict) or not dm.get("id"):
            continue
        rec_raw = dm.get("recipients") or {}
        if isinstance(rec_raw, dict):
            recs = [v for v in rec_raw.values() if isinstance(v, dict)]
        elif isinstance(rec_raw, list):
            recs = [v for v in rec_raw if isinstance(v, dict)]
        else:
            recs = []
        dms.append({"id": str(dm.get("id")), "type": _normalize_channel_type(dm.get("type", 1)), "recipients": recs})
    return rels, dms


def _config_path():
    return str(CONFIG_FILE) if CONFIG_FILE else os.path.join(BASE_DIR, "config.txt")


class _FallbackTypeDict(dict):
    """Dict fallback so newer Discord channel/message/relationship IDs never raise KeyError in discum."""

    def __missing__(self, key):
        return f"type_{key}"


def patch_discum_types():
    """Patches discum's gateway Types maps for modern Discord channel (Forum/Media) and message types."""
    global _DISCUM_PATCHED
    if _DISCUM_PATCHED:
        return
    try:
        from discum.gateway.types import Types
        ch_map = _FallbackTypeDict(Types.channelTypes)
        ch_map.update({
            14: "guild_directory",
            15: "guild_forum",
            16: "guild_media",
        })
        Types.channelTypes = ch_map
        Types.msgTypes = _FallbackTypeDict(Types.msgTypes)
        Types.relationshipTypes = _FallbackTypeDict(Types.relationshipTypes)
        _DISCUM_PATCHED = True
    except Exception:
        pass


def is_token_key(key):
    """Returns True for account token keys (e.g. 'token', 'token2'), excluding metadata/status keys."""
    return (
        isinstance(key, str)
        and key.startswith("token")
        and not key.startswith("token_status")
        and not key.endswith("_configured")
    )


def safe_session_user(gw):
    """Safely returns gateway session user dict without raising KeyError before READY."""
    sess = getattr(gw, "session", None)
    if sess is None:
        return {}
    sr = getattr(sess, "settings_ready", None)
    if isinstance(sr, dict) and isinstance(sr.get("user"), dict):
        return sr["user"]
    try:
        u = getattr(sess, "user", None)
        return u if isinstance(u, dict) else {}
    except KeyError:
        return {}


def normalize_token(raw_token):
    """Normalizes a pasted Discord user token without altering raw token characters or adding prefixes."""
    if not isinstance(raw_token, str):
        return ""
    tok = raw_token.strip()
    while len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
        tok = tok[1:-1].strip()
    if tok.lower().startswith("authorization:"):
        tok = tok.split(":", 1)[1].strip()
        while len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
            tok = tok[1:-1].strip()
    tok = "".join(tok.splitlines()).strip()
    return tok


def _sanitize_config_entry(key, val):
    k = str(key or "").replace("\r", "").replace("\n", "").strip()
    if not k or "=" in k:
        raise ValueError(f"Invalid config key: {key!r}")
    if is_token_key(k):
        return k, normalize_token(val if isinstance(val, str) else "")
    v = str("" if val is None else val).replace("\r", " ").replace("\n", " ")
    return k, v


def _read_config_file(config_path):
    config = {}
    if not os.path.exists(config_path):
        return config
    with open(config_path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, val = line.split("=", 1)
                k = key.strip()
                v = val.strip()
                config[k] = normalize_token(v) if is_token_key(k) else v
    return config


def read_config():
    with _CONFIG_LOCK:
        config_path = _config_path()
        try:
            config = _read_config_file(config_path)
        except Exception:
            config = {}

        # Overlay Supabase storm_config (tokens, API keys, settings) when enabled
        try:
            import supabase_db
            if supabase_db.is_enabled():
                remote = supabase_db.get_all_config()
                last_ok_fn = getattr(supabase_db, "last_fetch_ok", None)
                remote_ok = bool(last_ok_fn()) if callable(last_ok_fn) else False
                is_cloud_ephemeral = (
                    os.getenv("RENDER", "").strip().lower() == "true"
                    or os.getenv("DOCKER", "").strip() == "1"
                )
                if is_cloud_ephemeral and remote_ok:
                    config = {
                        k: (normalize_token(v) if is_token_key(k) else v)
                        for k, v in remote.items()
                    }
                else:
                    for k, v in remote.items():
                        if v != "" or k not in config or is_cloud_ephemeral:
                            config[k] = normalize_token(v) if is_token_key(k) else v
        except Exception:
            pass

        # Optional .env / Render env DISCORD_TOKEN & DISCORD_TOKEN2 serve as fallbacks when config/Supabase lack tokens
        try:
            import supabase_db
            for cfg_key, slot_num in (("token", 1), ("token2", 2)):
                if slot_num == 1:
                    raw_env = supabase_db.get_env_discord_token()
                else:
                    getter = getattr(supabase_db, "get_env_discord_token", None)
                    try:
                        raw_env = getter(slot=2) if getter else (os.getenv("DISCORD_TOKEN2") or os.getenv("TOKEN2") or "")
                    except TypeError:
                        raw_env = os.getenv("DISCORD_TOKEN2") or os.getenv("TOKEN2") or ""
                env_token = normalize_token(raw_env)
                current_token = normalize_token(config.get(cfg_key, ""))
                if env_token and (not current_token or current_token == "YOUR_TOKEN_HERE"):
                    config[cfg_key] = env_token
        except Exception:
            pass

        return config


def write_config(config_dict):
    normalized_updates = {}
    for k, v in (config_dict or {}).items():
        clean_k, clean_v = _sanitize_config_entry(k, v)
        normalized_updates[clean_k] = clean_v

    with _CONFIG_LOCK:
        config_path = _config_path()
        try:
            current = _read_config_file(config_path)
        except Exception as e:
            print(f"[{PROJECT_NAME}] Config read error before write: {e}")
            raise
        current.update(normalized_updates)
        tmp_path = None
        target_dir = os.path.dirname(os.path.abspath(config_path)) or BASE_DIR
        try:
            with tempfile.NamedTemporaryFile(
                dir=target_dir,
                prefix=".config_",
                suffix=".tmp",
                mode="w",
                encoding="utf-8",
                delete=False,
            ) as f:
                tmp_path = f.name
                for k, v in current.items():
                    f.write(f"{k}={v}\n")
            os.replace(tmp_path, config_path)
        except Exception as e:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            print(f"[{PROJECT_NAME}] Config write error: {e}")
            raise

    # Sync updated keys to Supabase storm_config outside _CONFIG_LOCK
    try:
        import supabase_db
        if supabase_db.is_enabled() and normalized_updates:
            ok = supabase_db.set_many_config(normalized_updates)
            if not ok:
                supabase_db.invalidate_cache()
                print(f"[{PROJECT_NAME}] Warning: Supabase config sync failed; invalidated cache.")
    except Exception as e:
        try:
            import supabase_db
            supabase_db.invalidate_cache()
        except Exception:
            pass
        print(f"[{PROJECT_NAME}] Warning: Supabase config sync error: {e}")

self_info_cache = {}

def _decode_token_user_id(token):
    tok = normalize_token(token)
    if not tok or "." not in tok:
        return ""
    part0 = tok.split(".", 1)[0].strip()
    if not part0:
        return ""
    try:
        padded = part0 + ("=" * (-len(part0) % 4))
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        uid = raw.decode("ascii")
        if uid.isdigit() and len(uid) >= 14:
            return uid
    except Exception:
        pass
    return ""


def get_self_info(token):
    token = normalize_token(token)
    if not token:
        return {"id": "", "username": "", "global_name": ""}
    reg_bot = get_registered_discord_bot(token)
    if reg_bot is not None:
        gw = getattr(reg_bot, "gateway", None)
        u = safe_session_user(gw) if gw is not None else {}
        if u and u.get("id"):
            info = {
                "id": str(u["id"]),
                "username": str(u.get("username", "")),
                "global_name": str(u.get("global_name", "") or u.get("username", "")),
            }
            self_info_cache[token] = info
            return info
    if token in self_info_cache:
        return self_info_cache[token]
    try:
        headers = discord_api_headers(token)
        r = discord_http_request(
            "GET",
            "https://discord.com/api/v9/users/@me",
            token,
            headers=headers,
            content_type=None,
            respect_circuit=True,
            timeout=5,
        )
        if r.status_code == 200:
            data = r.json()
            info = {
                "id": str(data.get('id', '')),
                "username": str(data.get('username', '')),
                "global_name": str(data.get('global_name', '') or data.get('username', ''))
            }
            if info["id"]:
                self_info_cache[token] = info
                return info
    except Exception:
        pass
    fallback_id = _decode_token_user_id(token)
    return {"id": fallback_id, "username": "", "global_name": ""}


def get_self_id(token):
    tok = normalize_token(token)
    if not tok:
        return ""
    reg_bot = get_registered_discord_bot(tok)
    if reg_bot is not None:
        gw = getattr(reg_bot, "gateway", None)
        u = safe_session_user(gw) if gw is not None else {}
        if u and u.get("id"):
            return str(u["id"])
    cached = self_info_cache.get(tok)
    if isinstance(cached, dict) and cached.get("id"):
        return str(cached["id"])
    decoded = _decode_token_user_id(tok)
    if decoded:
        return decoded
    return get_self_info(tok).get("id", "")

def is_owner_authorized(user_id, token=None, self_id=None):
    """Strict authorization: only bot owner ('self') and explicitly configured listener IDs."""
    config = read_config()
    raw_listener = (config.get("listener_id") or "").strip()
    if raw_listener.lower() in ("none", "off", "false", "disabled"):
        return False
    listener_id = raw_listener or "self"
    resolved_self_id = str(self_id or "") or (get_self_id(token) if token else "")
    user_id = str(user_id or "")
    if not user_id:
        return False

    if listener_id.lower() in ("*", "all", "public"):
        return bool(resolved_self_id) and user_id == resolved_self_id
    if listener_id.lower() == "self":
        return bool(resolved_self_id) and user_id == resolved_self_id
    allowed = [i.strip() for i in listener_id.split(",") if i.strip()]
    if "self" in [a.lower() for a in allowed] and resolved_self_id:
        allowed.append(resolved_self_id)
    return user_id in allowed


def is_authorized(user_id, token=None, self_id=None, is_bot=False):
    if is_bot:
        return False
    config = read_config()
    raw_listener = (config.get("listener_id") or "").strip()
    access_mode = (config.get("access_mode") or "").strip().lower()
    user_id = str(user_id or "")
    if not user_id:
        return False

    if access_mode == "private":
        return is_owner_authorized(user_id, token=token, self_id=self_id)
    if access_mode == "public" or raw_listener.lower() in ("*", "all", "public"):
        return True
    if raw_listener.lower() in ("none", "off", "false", "disabled"):
        return False
    return is_owner_authorized(user_id, token=token, self_id=self_id)

def is_developer(user_id):
    return str(user_id) == os.getenv("DEVELOPER_ID", "")

def log_to_nexus(name, rarity, account_id, image_url="", details="", bot_source="STORMGOD", status="success"):
    try:
        from web_server import add_log_structured
        add_log_structured(name, rarity, image_url, details, bot_source, status)
    except Exception:
        pass

def _chunk_discord_text(text, max_len=1950):
    raw = str(text or "")
    if len(raw) <= max_len:
        return [raw] if raw else []
    chunks = []
    cur = []
    cur_len = 0
    for line in raw.splitlines(keepends=True):
        if len(line) > max_len:
            if cur:
                chunks.append("".join(cur).rstrip("\n"))
                cur, cur_len = [], 0
            for start in range(0, len(line), max_len):
                chunks.append(line[start:start + max_len])
            continue
        if cur_len + len(line) > max_len:
            chunks.append("".join(cur).rstrip("\n"))
            cur, cur_len = [line], len(line)
        else:
            cur.append(line)
            cur_len += len(line)
    if cur:
        chunks.append("".join(cur).rstrip("\n"))
    return [c for c in chunks if c]

def _resolved_build_num():
    raw_build = (os.getenv("DISCORD_BUILD_NUM") or "").strip()
    return int(raw_build) if raw_build.isdigit() else DEFAULT_DISCORD_BUILD_NUM


def build_super_properties(user_agent=None, build_num=None):
    ua = str(user_agent or DISCORD_USER_AGENT)
    bnum = int(build_num or _resolved_build_num())
    payload = {
        "os": "Windows",
        "browser": "Chrome",
        "device": "",
        "system_locale": "en-US",
        "browser_user_agent": ua,
        "browser_version": "131.0.0",
        "os_version": "10",
        "referrer": "",
        "referring_domain": "",
        "referrer_current": "",
        "referring_domain_current": "",
        "release_channel": "stable",
        "client_build_number": bnum,
        "client_event_source": None,
    }
    return base64.b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")


def _chrome_major(ua):
    raw = str(ua or "")
    idx = raw.find("Chrome/")
    if idx != -1:
        part = raw[idx + 7:].split(".", 1)[0]
        if part.isdigit():
            return part
    return "131"


def discord_api_headers(token, content_type="application/json", bot=None):
    bot = bot or get_registered_discord_bot(token)
    bot_hdrs = getattr(getattr(bot, "s", None), "headers", None)
    is_hdr_map = isinstance(bot_hdrs, Mapping)
    ua = (bot_hdrs.get("User-Agent") if is_hdr_map else None) or DISCORD_USER_AGENT
    super_props = (bot_hdrs.get("X-Super-Properties") if is_hdr_map else None) or build_super_properties(ua)
    major = _chrome_major(ua)
    hdr = {
        "Authorization": normalize_token(token),
        "User-Agent": ua,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://discord.com",
        "Referer": "https://discord.com/channels/@me",
        "Sec-Ch-Ua": (bot_hdrs.get("Sec-Ch-Ua") if is_hdr_map else None) or f'" Not A;Brand";v="99", "Chromium";v="{major}", "Google Chrome";v="{major}"',
        "Sec-Ch-Ua-Mobile": (bot_hdrs.get("Sec-Ch-Ua-Mobile") if is_hdr_map else None) or "?0",
        "Sec-Ch-Ua-Platform": (bot_hdrs.get("Sec-Ch-Ua-Platform") if is_hdr_map else None) or '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "X-Debug-Options": "bugReporterEnabled",
        "X-Discord-Locale": "en-US",
        "X-Super-Properties": super_props,
    }
    if is_hdr_map and bot_hdrs.get("X-Fingerprint"):
        hdr["X-Fingerprint"] = bot_hdrs.get("X-Fingerprint")
    if content_type:
        hdr["Content-Type"] = content_type
    return hdr


def discord_http_request(
    method,
    url,
    token,
    headers=None,
    content_type="application/json",
    bot=None,
    min_interval=0.0,
    respect_cooldown=False,
    max_wait=5.0,
    respect_circuit=False,
    cancel_event=None,
    **kwargs,
):
    """Performs a controlled Discord REST request reusing discum session cookies/X-Fingerprint with finite timeouts and cooldown tracking."""
    tok = normalize_token(token)
    bot = bot or get_registered_discord_bot(tok)

    if respect_circuit and is_discord_rest_circuit_open(tok):
        return _make_synthetic_rest_response(401, "Discord REST paused after 401/403 (protecting token).")

    req_kwargs = dict(kwargs)
    if req_kwargs.get("params") is None:
        req_kwargs.pop("params", None)
    if req_kwargs.get("json") is None:
        req_kwargs.pop("json", None)
    raw_timeout = req_kwargs.get("timeout", None)
    if raw_timeout is None:
        req_kwargs["timeout"] = 10
    elif isinstance(raw_timeout, (int, float)) and raw_timeout <= 0:
        req_kwargs["timeout"] = 10

    def _sleep_abortable(secs):
        if secs <= 0:
            return False
        if cancel_event is not None:
            return bool(cancel_event.wait(secs))
        time.sleep(secs)
        return False

    if respect_cooldown and tok:
        cd = get_discord_rest_cooldown(tok)
        if cd > 0.0:
            if cd > max(0.0, float(max_wait)):
                return _make_synthetic_rest_response(429, "Discord rate-limit cooldown active.", retry_after=cd)
            if _sleep_abortable(cd):
                return _make_synthetic_rest_response(499, "Cancelled during Discord cooldown.")

    if tok and float(min_interval or 0.0) > 0.0:
        key = _token_hash(tok)
        gap = 0.0
        with _CLIENT_REGISTRY_LOCK:
            now_m = time.monotonic()
            prev = float(_REST_LAST_REQ_TS.get(key) or 0.0)
            target_t = prev + float(min_interval)
            if target_t > now_m:
                gap = target_t - now_m
                _REST_LAST_REQ_TS[key] = target_t
            else:
                _REST_LAST_REQ_TS[key] = now_m
        if gap > 0.0 and _sleep_abortable(gap):
            return _make_synthetic_rest_response(499, "Cancelled during REST spacing.")
    elif tok:
        with _CLIENT_REGISTRY_LOCK:
            _REST_LAST_REQ_TS[_token_hash(tok)] = time.monotonic()

    merged = discord_api_headers(tok, content_type=content_type, bot=bot)
    if isinstance(headers, Mapping):
        merged.update(dict(headers))

    m_up = str(method or "GET").upper()
    sess = getattr(bot, "s", None)
    if sess is not None and callable(getattr(sess, "request", None)):
        resp = sess.request(m_up, url, headers=merged, **req_kwargs)
    else:
        import requests
        if m_up == "GET":
            resp = requests.get(url, headers=merged, **req_kwargs)
        elif m_up == "POST":
            resp = requests.post(url, headers=merged, **req_kwargs)
        elif m_up == "PATCH":
            resp = requests.patch(url, headers=merged, **req_kwargs)
        elif m_up == "DELETE":
            resp = requests.delete(url, headers=merged, **req_kwargs)
        else:
            resp = requests.request(m_up, url, headers=merged, **req_kwargs)

    parsed_json = None
    st = int(getattr(resp, "status_code", 0) or 0)
    if st == 429:
        try:
            parsed_json = resp.json()
        except Exception:
            parsed_json = None
    record_discord_rest_response(tok, st, headers=getattr(resp, "headers", None), json_data=parsed_json)
    return resp


def _discord_post_with_retry(url, headers, json_payload, timeout=10, token=""):
    tok = token or (headers.get("Authorization") if isinstance(headers, Mapping) else "")
    r = discord_http_request("POST", url, tok, headers=headers, json=json_payload, timeout=timeout)
    if getattr(r, "status_code", None) == 429:
        retry_s = 1.0
        try:
            retry_s = min(5.0, max(0.05, float((r.json() or {}).get("retry_after", 1.0))))
        except Exception:
            retry_s = 1.0
        time.sleep(retry_s)
        r = discord_http_request("POST", url, tok, headers=headers, json=json_payload, timeout=timeout)
    return r


def _discord_patch_with_retry(url, headers, json_payload, timeout=10, token=""):
    tok = token or (headers.get("Authorization") if isinstance(headers, Mapping) else "")
    r = discord_http_request("PATCH", url, tok, headers=headers, json=json_payload, timeout=timeout)
    if getattr(r, "status_code", None) == 429:
        retry_s = 1.0
        try:
            retry_s = min(5.0, max(0.05, float((r.json() or {}).get("retry_after", 1.0))))
        except Exception:
            retry_s = 1.0
        time.sleep(retry_s)
        r = discord_http_request("PATCH", url, tok, headers=headers, json=json_payload, timeout=timeout)
    return r


def send_text_message_with_id(token, channel_id, content="", bot=None, reply_to_message_id=None, guild_id=None, mention_replied_user=True, header_bot=None):
    """Sends a text message (optionally inline replying) and returns (ok: bool, message_id: str|None)."""
    token = normalize_token(token)
    chunks = _chunk_discord_text(content, max_len=1950)
    if not chunks:
        return False, None

    headers = discord_api_headers(token, bot=header_bot or bot)
    url = f"https://discord.com/api/v9/channels/{channel_id}/messages"
    first_id = None
    all_ok = True

    for idx, chunk in enumerate(chunks):
        sent_ok = False
        abort_auth = False
        msg_id = None
        if bot is not None and not reply_to_message_id:
            try:
                resp = bot.sendMessage(channel_id, chunk)
                status = getattr(resp, "status_code", None)
                if status in (401, 403):
                    abort_auth = True
                elif status is None or status in (200, 201):
                    sent_ok = True
                    try:
                        j = resp.json() if hasattr(resp, "json") else {}
                        if isinstance(j, dict) and j.get("id"):
                            msg_id = str(j["id"])
                    except Exception:
                        pass
            except Exception:
                sent_ok = False

        if abort_auth:
            all_ok = False
            break

        if not sent_ok and token:
            payload = {"content": chunk}
            if reply_to_message_id and idx == 0:
                ref = {"message_id": str(reply_to_message_id), "fail_if_not_exists": False}
                if guild_id:
                    ref["guild_id"] = str(guild_id)
                payload["message_reference"] = ref
                payload["allowed_mentions"] = {"replied_user": bool(mention_replied_user)}
            try:
                r = _discord_post_with_retry(url, headers, payload, timeout=10)
                sent_ok = r.status_code in (200, 201)
                if sent_ok:
                    try:
                        j = r.json()
                        if isinstance(j, dict) and j.get("id"):
                            msg_id = str(j["id"])
                    except Exception:
                        pass
                else:
                    print(f"[{PROJECT_NAME}] Discord send failed ({r.status_code}) in ch:{channel_id}")
                    if r.status_code in (401, 403):
                        abort_auth = True
            except Exception as e:
                print(f"[{PROJECT_NAME}] Discord send exception in ch:{channel_id}: {e}")
                sent_ok = False

        if idx == 0:
            first_id = msg_id
        if not sent_ok:
            all_ok = False
        if abort_auth:
            break

    return all_ok, first_id


def edit_text_message(token, channel_id, message_id, content, bot=None):
    """Edits an existing Discord message in place for real-time ASCII text animations."""
    tok = normalize_token(token)
    if not tok or not channel_id or not message_id:
        return False
    chunks = _chunk_discord_text(content, max_len=1950)
    if not chunks:
        return False
    try:
        r = _discord_patch_with_retry(
            f"https://discord.com/api/v9/channels/{channel_id}/messages/{message_id}",
            discord_api_headers(tok, bot=bot),
            {"content": chunks[0]},
            timeout=10,
        )
        return r.status_code in (200, 201)
    except Exception:
        return False


def send_text_to_discord(token, channel_id, content="", bot=None, reply_to_message_id=None, guild_id=None, mention_replied_user=True):
    """Sends a text message safely (<=1950 chars/chunk) via discum bot with direct REST reply support."""
    ok, _ = send_text_message_with_id(
        token,
        channel_id,
        content=content,
        bot=bot,
        reply_to_message_id=reply_to_message_id,
        guild_id=guild_id,
        mention_replied_user=mention_replied_user,
    )
    return ok


_ORIG_SEND_TEXT = send_text_to_discord

def send_image_to_discord(token, channel_id, file_path, content="", components=None, auto_delete_delay=0):
    import json, threading, time
    token = normalize_token(token)
    url = f"https://discord.com/api/v9/channels/{channel_id}/messages"
    headers = discord_api_headers(token, content_type=None)
    allow_components = bool(components) and token.startswith("Bot ")
    try:
        with open(file_path, "rb") as f:
            payload = {}
            if content:
                payload["content"] = content
            if allow_components:
                payload["components"] = components

            data = {"payload_json": json.dumps(payload)} if allow_components else {"content": content}
            r = discord_http_request("POST", url, token, headers=headers, content_type=None, files={"file": ("response.png", f, "image/png")}, data=data, timeout=12)
            if r.status_code not in (200, 201) and allow_components:
                f.seek(0)
                r = discord_http_request("POST", url, token, headers=headers, content_type=None, files={"file": ("response.png", f, "image/png")}, data={"content": content}, timeout=12)

            if r.status_code in (200, 201) and auto_delete_delay > 0:
                try:
                    msg_id = r.json().get("id")
                    if msg_id:
                        def delayed_del():
                            time.sleep(auto_delete_delay)
                            try:
                                discord_http_request("DELETE", f"https://discord.com/api/v9/channels/{channel_id}/messages/{msg_id}", token, headers=headers, content_type=None, timeout=5)
                            except Exception: pass
                        threading.Thread(target=delayed_del, daemon=True).start()
                except Exception: pass
            return r.status_code in (200, 201)
    except Exception as e:
        print(f"[{PROJECT_NAME}] send_image_to_discord exception: {e}")
        return False

def send_file_to_discord(token, channel_id, file_path, content="", filename=None, timeout=120):
    """
    Uploads an arbitrary media file (audio/video/etc.) to a Discord channel.
    Returns (success: bool, status_code: int, error_msg: str).
    """
    import mimetypes
    token = normalize_token(token)
    url = f"https://discord.com/api/v9/channels/{channel_id}/messages"
    headers = discord_api_headers(token, content_type=None)
    upload_name = filename or os.path.basename(file_path)
    mime_type = mimetypes.guess_type(upload_name)[0] or "application/octet-stream"
    try:
        with open(file_path, "rb") as f:
            files = {"file": (upload_name, f, mime_type)}
            data = {"content": content} if content else {}
            r = discord_http_request("POST", url, token, headers=headers, content_type=None, files=files, data=data, timeout=timeout)
            if r.status_code in [200, 201]:
                return True, r.status_code, ""
            return False, r.status_code, r.text[:240]
    except Exception as e:
        print(f"[{PROJECT_NAME}] send_file_to_discord exception: {e}")
        return False, 0, str(e)


def send_voice_message_to_discord(token, channel_id, ogg_path, duration_secs, waveform_b64, reply_to_message_id=None, timeout=120):
    """
    Uploads an Opus .ogg file via Discord's 3-step attachments flow and sends it as a native
    Discord Voice Message (flags: 8192 with duration_secs and base64 waveform).
    Returns {"ok": bool, "status_code": int, "message": dict, "error": str}.
    """
    import requests
    tok = normalize_token(token)
    if not tok:
        return {"ok": False, "status_code": 0, "message": {}, "error": "Missing Discord token."}
    if not ogg_path or not os.path.exists(ogg_path):
        return {"ok": False, "status_code": 0, "message": {}, "error": "Voice OGG file missing."}

    file_size = os.path.getsize(ogg_path)
    headers = discord_api_headers(tok)
    try:
        # Step 1: Request upload slot
        r1 = discord_http_request(
            "POST",
            f"https://discord.com/api/v9/channels/{channel_id}/attachments",
            tok,
            headers=headers,
            json={"files": [{"id": "0", "filename": "voice-message.ogg", "file_size": file_size}]},
            timeout=15,
        )
        if r1.status_code not in (200, 201):
            return {"ok": False, "status_code": r1.status_code, "message": {}, "error": f"Attachment slot failed ({r1.status_code}): {r1.text[:200]}"}
        atts = (r1.json() or {}).get("attachments") or []
        if not atts or not atts[0].get("upload_url") or not atts[0].get("upload_filename"):
            return {"ok": False, "status_code": r1.status_code, "message": {}, "error": "Discord returned incomplete upload slot metadata."}
        upload_url = atts[0]["upload_url"]
        uploaded_filename = atts[0]["upload_filename"]

        # Step 2: Upload raw audio/ogg bytes to pre-signed URL without Discord Authorization header
        with open(ogg_path, "rb") as f:
            audio_bytes = f.read()
        r2 = requests.put(
            upload_url,
            headers={"Content-Type": "audio/ogg"},
            data=audio_bytes,
            timeout=timeout,
        )
        if r2.status_code not in (200, 201, 204):
            return {"ok": False, "status_code": r2.status_code, "message": {}, "error": f"Audio PUT failed ({r2.status_code}): {r2.text[:160]}"}

        # Step 3: Post native Voice Message (flags: 8192)
        payload = {
            "flags": 8192,
            "attachments": [{
                "id": "0",
                "filename": "voice-message.ogg",
                "uploaded_filename": uploaded_filename,
                "duration_secs": round(float(duration_secs), 2),
                "waveform": str(waveform_b64 or ""),
            }],
        }
        if reply_to_message_id:
            payload["message_reference"] = {"message_id": str(reply_to_message_id), "fail_if_not_exists": False}
        r3 = discord_http_request(
            "POST",
            f"https://discord.com/api/v9/channels/{channel_id}/messages",
            tok,
            headers=headers,
            json=payload,
            timeout=20,
        )
        if r3.status_code in (200, 201):
            return {"ok": True, "status_code": r3.status_code, "message": r3.json() or {}, "error": ""}
        return {"ok": False, "status_code": r3.status_code, "message": {}, "error": f"Voice message post failed ({r3.status_code}): {r3.text[:200]}"}
    except Exception as e:
        return {"ok": False, "status_code": 0, "message": {}, "error": str(e)}
