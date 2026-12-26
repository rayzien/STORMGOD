"""
supabase_db.py — Lightweight Supabase REST client for STORM GOD (zero extra deps).

Uses only `requests` and `.env` credentials:
  - USE_SUPABASE=true|false
  - SUPABASE_URL=https://<project-ref>.supabase.co
  - SUPABASE_SECRET_KEY=...        (preferred server-side key; works with RLS enabled)
  - SUPABASE_SERVICE_ROLE_KEY=...  (legacy alias for secret key)
  - SUPABASE_PUBLISHABLE_KEY=...   (fallback if no secret key is provided)

All tables use the `storm_` prefix so shared Supabase projects remain untouched:
  - storm_config          (tokens, API keys, prefix, quality settings, disabled_cogs, etc.)
  - storm_saved_messages  (messages saved via .save / viewed via .saved)
  - storm_history         (optional event history logs)
"""
import os
import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")

TABLE_CONFIG = "storm_config"
TABLE_SAVED = "storm_saved_messages"
TABLE_HISTORY = "storm_history"
TABLE_MEDIA_HISTORY = "storm_media_history"
TABLE_LIKED = "storm_liked_media"

_CACHE_TTL = 15.0  # seconds
_TIMEOUT = 10
_LOCK = threading.RLock()
_CONFIG_CACHE = {"ts": 0.0, "data": None, "ok": False}
_ENV_LOADED = False


def _load_env_file():
    """Loads .env into os.environ without overriding already-set environment vars."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    try:
        from dotenv import load_dotenv
        load_dotenv(ENV_PATH, override=False)
        return
    except ImportError:
        pass
    if not os.path.exists(ENV_PATH):
        return
    try:
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


def get_env_discord_token(slot=1):
    """Returns DISCORD_TOKEN / TOKEN (or DISCORD_TOKEN2 / TOKEN2 for slot=2) from .env/environment if set."""
    _load_env_file()
    if int(slot) == 2:
        val = os.getenv("DISCORD_TOKEN2") or os.getenv("TOKEN2") or ""
    else:
        val = os.getenv("DISCORD_TOKEN") or os.getenv("TOKEN") or ""
    val = val.strip().strip('"').strip("'")
    if val == "YOUR_TOKEN_HERE":
        return ""
    return val


def _get_credentials():
    _load_env_file()
    enabled_flag = os.getenv("USE_SUPABASE", "true").strip().lower()
    if enabled_flag in ("false", "0", "no", "off"):
        return "", ""
    url = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
    key = (
        os.getenv("SUPABASE_SECRET_KEY")
        or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        or os.getenv("SUPABASE_PUBLISHABLE_KEY")
        or os.getenv("SUPABASE_ANON_KEY")
        or ""
    ).strip()
    return url, key


def is_enabled():
    url, key = _get_credentials()
    return bool(url and key)


def _headers(key, extra=None):
    hdr = {
        "apikey": key,
        "Content-Type": "application/json",
    }
    # Legacy JWT keys (eyJ...) also work as Bearer tokens; modern sb_secret_/sb_publishable_ use apikey header.
    if key.startswith("eyJ"):
        hdr["Authorization"] = f"Bearer {key}"
    if extra:
        hdr.update(extra)
    return hdr


def _infer_category(key):
    k = (key or "").lower()
    if "token" in k or "api_key" in k or "apikey" in k or "secret" in k or "auth" in k:
        return "auth"
    if "music" in k or "video" in k:
        return "media"
    if "cog" in k:
        return "cogs"
    if "afk" in k or "phrase" in k:
        return "afk"
    return "general"


def invalidate_cache():
    with _LOCK:
        _CONFIG_CACHE["ts"] = 0.0
        _CONFIG_CACHE["data"] = None
        _CONFIG_CACHE["ok"] = False


def last_fetch_ok():
    with _LOCK:
        return bool(_CONFIG_CACHE.get("ok"))


# ── storm_config ──────────────────────────────────────────────────────────

def get_all_config(use_cache=True):
    """Fetches all key/value rows from storm_config. Returns {} if unavailable."""
    url, key = _get_credentials()
    if not (url and key):
        with _LOCK:
            _CONFIG_CACHE["ok"] = False
        return {}

    now = time.time()
    with _LOCK:
        if use_cache and _CONFIG_CACHE["data"] is not None and (now - _CONFIG_CACHE["ts"]) < _CACHE_TTL:
            return dict(_CONFIG_CACHE["data"])

    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_CONFIG}",
            headers=_headers(key),
            params={"select": "key,value"},
            timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            with _LOCK:
                _CONFIG_CACHE["ok"] = False
                cached = dict(_CONFIG_CACHE["data"] or {})
            return cached
        rows = r.json()
        data = {str(row["key"]): str(row.get("value", "")) for row in rows if row.get("key")}
        with _LOCK:
            _CONFIG_CACHE["ts"] = time.time()
            _CONFIG_CACHE["data"] = data
            _CONFIG_CACHE["ok"] = True
        return dict(data)
    except Exception:
        with _LOCK:
            _CONFIG_CACHE["ok"] = False
            cached = dict(_CONFIG_CACHE["data"] or {})
        return cached


def get_config(config_key, default=None):
    return get_all_config().get(config_key, default)


def set_many_config(mapping, category=None):
    """Upserts a dict of key/value pairs into storm_config."""
    url, key = _get_credentials()
    if not (url and key) or not mapping:
        return False

    now_iso = datetime.now(timezone.utc).isoformat()
    payload = [
        {
            "key": str(k),
            "value": str(v),
            "category": category or _infer_category(str(k)),
            "updated_at": now_iso,
        }
        for k, v in mapping.items()
    ]
    try:
        r = requests.post(
            f"{url}/rest/v1/{TABLE_CONFIG}",
            headers=_headers(key, {"Prefer": "resolution=merge-duplicates,return=minimal"}),
            params={"on_conflict": "key"},
            json=payload,
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 201, 204):
            invalidate_cache()
            return True
    except Exception:
        pass
    return False


def set_config(config_key, value, category=None):
    return set_many_config({config_key: value}, category=category)


def delete_config(config_key):
    url, key = _get_credentials()
    if not (url and key):
        return False
    try:
        r = requests.delete(
            f"{url}/rest/v1/{TABLE_CONFIG}",
            headers=_headers(key),
            params={"key": f"eq.{config_key}"},
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 204):
            invalidate_cache()
            return True
    except Exception:
        pass
    return False


# ── storm_saved_messages ──────────────────────────────────────────────────

def save_message(record):
    """
    Inserts a saved message record into storm_saved_messages.
    Returns (ok: bool, record_id: int | None, already_saved: bool).
    """
    url, key = _get_credentials()
    if not (url and key):
        return False, None, False

    msg_id = str(record.get("message_id") or "")
    try:
        if msg_id:
            chk = requests.get(
                f"{url}/rest/v1/{TABLE_SAVED}",
                headers=_headers(key),
                params={"select": "id", "message_id": f"eq.{msg_id}", "limit": "1"},
                timeout=_TIMEOUT,
            )
            if chk.status_code == 200 and chk.json():
                return True, int(chk.json()[0]["id"]), True

        r = requests.post(
            f"{url}/rest/v1/{TABLE_SAVED}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            json=record,
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 201) and r.json():
            return True, int(r.json()[0]["id"]), False
    except Exception:
        pass
    return False, None, False


def get_saved_message(record_id):
    """Returns (ok: bool, row_dict | None)."""
    url, key = _get_credentials()
    if not (url and key):
        return False, None
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_SAVED}",
            headers=_headers(key),
            params={"select": "*", "id": f"eq.{int(record_id)}", "limit": "1"},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            rows = r.json()
            return True, (rows[0] if rows else None)
    except Exception:
        pass
    return False, None


def list_saved_messages(limit=8, offset=0):
    """Returns (ok: bool, total: int, rows: list[dict])."""
    url, key = _get_credentials()
    if not (url and key):
        return False, 0, []
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_SAVED}",
            headers=_headers(key, {"Prefer": "count=exact"}),
            params={"select": "*", "order": "id.desc", "limit": str(limit), "offset": str(offset)},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            content_range = r.headers.get("Content-Range", "")
            total = int(content_range.split("/")[-1]) if "/" in content_range and content_range.split("/")[-1].isdigit() else len(r.json())
            return True, total, r.json()
    except Exception:
        pass
    return False, 0, []


def search_saved_messages(query, limit=8):
    """Returns (ok: bool, total: int, rows: list[dict])."""
    url, key = _get_credentials()
    if not (url and key):
        return False, 0, []
    # Escape commas/parens that break PostgREST or=(...) syntax
    safe = (query or "").replace(",", " ").replace("(", " ").replace(")", " ").strip()
    if not safe:
        return True, 0, []
    pat = f"*{safe}*"
    or_filter = f"(content.ilike.{pat},author_name.ilike.{pat},note.ilike.{pat})"
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_SAVED}",
            headers=_headers(key, {"Prefer": "count=exact"}),
            params={"select": "*", "or": or_filter, "order": "id.desc", "limit": str(limit)},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            content_range = r.headers.get("Content-Range", "")
            total = int(content_range.split("/")[-1]) if "/" in content_range and content_range.split("/")[-1].isdigit() else len(r.json())
            return True, total, r.json()
    except Exception:
        pass
    return False, 0, []


def delete_saved_message(record_id):
    """Returns (ok: bool, deleted_count: int)."""
    url, key = _get_credentials()
    if not (url and key):
        return False, 0
    try:
        r = requests.delete(
            f"{url}/rest/v1/{TABLE_SAVED}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            params={"id": f"eq.{int(record_id)}"},
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 204):
            rows = r.json() if r.text else []
            return True, len(rows)
    except Exception:
        pass
    return False, 0


def clear_saved_messages():
    """Deletes all rows from storm_saved_messages. Returns (ok: bool, deleted_count: int)."""
    url, key = _get_credentials()
    if not (url and key):
        return False, 0
    try:
        r = requests.delete(
            f"{url}/rest/v1/{TABLE_SAVED}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            params={"id": "gte.0"},
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 204):
            rows = r.json() if r.text else []
            return True, len(rows)
    except Exception:
        pass
    return False, 0


# ── storm_history ─────────────────────────────────────────────────────────

def add_history_entry(entry):
    url, key = _get_credentials()
    if not (url and key):
        return False
    payload = {
        "time": str(entry.get("time", "")),
        "name": str(entry.get("name", "")),
        "rarity": str(entry.get("rarity", "")),
        "image_url": str(entry.get("image_url", "")),
        "details": str(entry.get("details", "")),
        "bot_source": str(entry.get("bot_source", "STORMGOD")),
        "status": str(entry.get("status", "success")),
    }
    try:
        r = requests.post(
            f"{url}/rest/v1/{TABLE_HISTORY}",
            headers=_headers(key, {"Prefer": "return=minimal"}),
            json=payload,
            timeout=_TIMEOUT,
        )
        return r.status_code in (200, 201, 204)
    except Exception:
        return False


# ── storm_media_history (downloaded music & videos) ───────────────────────

def add_media_history(record):
    url, key = _get_credentials()
    if not (url and key):
        return False, None
    try:
        r = requests.post(
            f"{url}/rest/v1/{TABLE_MEDIA_HISTORY}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            json=record,
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 201) and r.json():
            return True, int(r.json()[0]["id"])
    except Exception:
        pass
    return False, None


def list_media_history(media_type=None, limit=50, offset=0):
    """Returns (ok: bool, total: int, rows: list[dict])."""
    url, key = _get_credentials()
    if not (url and key):
        return False, 0, []
    params = {"select": "*", "order": "id.desc", "limit": str(limit), "offset": str(offset)}
    if media_type in ("music", "video"):
        params["media_type"] = f"eq.{media_type}"
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_MEDIA_HISTORY}",
            headers=_headers(key, {"Prefer": "count=exact"}),
            params=params,
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            cr = r.headers.get("Content-Range", "")
            total = int(cr.split("/")[-1]) if "/" in cr and cr.split("/")[-1].isdigit() else len(r.json())
            return True, total, r.json()
    except Exception:
        pass
    return False, 0, []


def clear_media_history():
    url, key = _get_credentials()
    if not (url and key):
        return False, 0
    try:
        r = requests.delete(
            f"{url}/rest/v1/{TABLE_MEDIA_HISTORY}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            params={"id": "gte.0"},
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 204):
            return True, len(r.json() if r.text else [])
    except Exception:
        pass
    return False, 0


# ── storm_liked_media (separate liked music & videos database) ────────────

def add_liked_media(record):
    """Returns (ok: bool, record_id: int | None, already_liked: bool)."""
    url, key = _get_credentials()
    if not (url and key):
        return False, None, False
    media_url = str(record.get("url") or "").strip()
    try:
        if media_url:
            chk = requests.get(
                f"{url}/rest/v1/{TABLE_LIKED}",
                headers=_headers(key),
                params={"select": "id", "url": f"eq.{media_url}", "limit": "1"},
                timeout=_TIMEOUT,
            )
            if chk.status_code == 200 and chk.json():
                return True, int(chk.json()[0]["id"]), True

        r = requests.post(
            f"{url}/rest/v1/{TABLE_LIKED}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            json=record,
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 201) and r.json():
            return True, int(r.json()[0]["id"]), False
    except Exception:
        pass
    return False, None, False


def get_liked_media(record_id):
    url, key = _get_credentials()
    if not (url and key):
        return False, None
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_LIKED}",
            headers=_headers(key),
            params={"select": "*", "id": f"eq.{int(record_id)}", "limit": "1"},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            rows = r.json()
            return True, (rows[0] if rows else None)
    except Exception:
        pass
    return False, None


def list_liked_media(media_type=None, limit=50, offset=0):
    url, key = _get_credentials()
    if not (url and key):
        return False, 0, []
    params = {"select": "*", "order": "id.desc", "limit": str(limit), "offset": str(offset)}
    if media_type in ("music", "video"):
        params["media_type"] = f"eq.{media_type}"
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_LIKED}",
            headers=_headers(key, {"Prefer": "count=exact"}),
            params=params,
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            cr = r.headers.get("Content-Range", "")
            total = int(cr.split("/")[-1]) if "/" in cr and cr.split("/")[-1].isdigit() else len(r.json())
            return True, total, r.json()
    except Exception:
        pass
    return False, 0, []


def search_liked_media(query, limit=25):
    url, key = _get_credentials()
    if not (url and key):
        return False, 0, []
    safe = (query or "").replace(",", " ").replace("(", " ").replace(")", " ").strip()
    if not safe:
        return True, 0, []
    pat = f"*{safe}*"
    or_filter = f"(title.ilike.{pat},uploader.ilike.{pat},source.ilike.{pat},note.ilike.{pat})"
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_LIKED}",
            headers=_headers(key, {"Prefer": "count=exact"}),
            params={"select": "*", "or": or_filter, "order": "id.desc", "limit": str(limit)},
            timeout=_TIMEOUT,
        )
        if r.status_code == 200:
            cr = r.headers.get("Content-Range", "")
            total = int(cr.split("/")[-1]) if "/" in cr and cr.split("/")[-1].isdigit() else len(r.json())
            return True, total, r.json()
    except Exception:
        pass
    return False, 0, []


def delete_liked_media(record_id):
    url, key = _get_credentials()
    if not (url and key):
        return False, 0
    try:
        r = requests.delete(
            f"{url}/rest/v1/{TABLE_LIKED}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            params={"id": f"eq.{int(record_id)}"},
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 204):
            return True, len(r.json() if r.text else [])
    except Exception:
        pass
    return False, 0


def clear_liked_media():
    url, key = _get_credentials()
    if not (url and key):
        return False, 0
    try:
        r = requests.delete(
            f"{url}/rest/v1/{TABLE_LIKED}",
            headers=_headers(key, {"Prefer": "return=representation"}),
            params={"id": "gte.0"},
            timeout=_TIMEOUT,
        )
        if r.status_code in (200, 204):
            return True, len(r.json() if r.text else [])
    except Exception:
        pass
    return False, 0


def ping_health():
    """Lightweight heartbeat query to prevent Supabase free-tier project pause."""
    url, key = _get_credentials()
    if not (url and key):
        return False
    try:
        r = requests.get(
            f"{url}/rest/v1/{TABLE_CONFIG}",
            headers=_headers(key),
            params={"select": "key", "limit": "1"},
            timeout=_TIMEOUT,
        )
        return r.status_code == 200
    except Exception:
        return False
