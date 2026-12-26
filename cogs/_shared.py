"""
cogs/_shared.py — Shared SQLite storage, SSRF-safe public HTTP helpers,
path confinement, and pure-ASCII formatting helpers for STORM GOD modular cogs.
Prefixed with `_` so CogManager.discover() never loads this module as a cog.
"""

import contextlib
from datetime import datetime, timezone
import os
import re
import sqlite3
import threading
from urllib.parse import urljoin, urlparse

import requests

import awake_engine

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "storm_modules.db")
DEFAULT_UA = "STORMGOD-Module/1.0 (+https://github.com/rayzien/STORMGOD)"

_DB_LOCK = threading.RLock()
_INIT_DONE_PATH = ""

DISCORD_EPOCH_MS = 1420070400000


def utc_now_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def init_db():
    global _INIT_DONE_PATH
    with _DB_LOCK:
        parent = os.path.dirname(DB_PATH)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS saved_profiles (
                    user_id TEXT PRIMARY KEY,
                    username TEXT DEFAULT '',
                    global_name TEXT DEFAULT '',
                    avatar_url TEXT DEFAULT '',
                    banner_url TEXT DEFAULT '',
                    bio TEXT DEFAULT '',
                    mutual_guilds_json TEXT DEFAULT '[]',
                    note TEXT DEFAULT '',
                    saved_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS tracked_profiles (
                    user_id TEXT PRIMARY KEY,
                    label TEXT DEFAULT '',
                    last_username TEXT DEFAULT '',
                    last_global_name TEXT DEFAULT '',
                    last_avatar TEXT DEFAULT '',
                    last_status TEXT DEFAULT '',
                    last_activity TEXT DEFAULT '',
                    enabled INTEGER DEFAULT 1,
                    updated_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS profile_changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    field TEXT NOT NULL,
                    old_val TEXT DEFAULT '',
                    new_val TEXT DEFAULT '',
                    detected_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS user_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    field TEXT NOT NULL,
                    old_val TEXT DEFAULT '',
                    new_val TEXT DEFAULT '',
                    detected_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS todos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    category TEXT DEFAULT 'general',
                    done INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT '',
                    done_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS habits (
                    name TEXT PRIMARY KEY,
                    streak INTEGER DEFAULT 0,
                    best_streak INTEGER DEFAULT 0,
                    last_done_date TEXT DEFAULT '',
                    total_count INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    category TEXT DEFAULT 'general',
                    body TEXT DEFAULT '',
                    updated_at TEXT DEFAULT ''
                );
                """
            )
            conn.commit()
            _INIT_DONE_PATH = DB_PATH
        finally:
            conn.close()


@contextlib.contextmanager
def get_conn():
    with _DB_LOCK:
        if _INIT_DONE_PATH != DB_PATH or not os.path.exists(DB_PATH):
            init_db()
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def confine_path(base_dir: str, user_path: str) -> str:
    """Resolves user_path strictly inside base_dir, rejecting traversal and root itself."""
    raw = str(user_path or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Empty or invalid file path.")
    real_base = os.path.realpath(base_dir)
    candidate = os.path.realpath(os.path.join(real_base, raw))
    if os.path.commonpath([real_base, candidate]) != real_base or candidate == real_base:
        raise ValueError("Path escapes allowed base directory.")
    return candidate


def safe_public_get(
    url: str,
    headers=None,
    timeout: int = 10,
    max_bytes: int = 2_000_000,
    max_redirects: int = 5,
    as_bytes: bool = False,
):
    """SSRF-safe HTTP GET following redirects manually after validating each hop."""
    curr = str(url or "").strip()
    if not curr:
        return False, "Missing URL", b"" if as_bytes else ""
    req_headers = {"User-Agent": DEFAULT_UA}
    if isinstance(headers, dict):
        req_headers.update(headers)

    hops = []
    for _ in range(max_redirects + 1):
        if not awake_engine.is_safe_public_url(curr, resolve_dns=True):
            return False, f"Blocked unsafe or private URL: {curr}", b"" if as_bytes else ""
        try:
            resp = requests.get(
                curr,
                headers=req_headers,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
        except Exception as e:
            return False, f"Request failed: {e}", b"" if as_bytes else ""

        hops.append({"url": curr, "status": resp.status_code, "location": resp.headers.get("Location", "")})
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("Location")
            resp.close()
            if not loc:
                return False, f"Redirect {resp.status_code} missing Location header", b"" if as_bytes else ""
            curr = urljoin(curr, loc.strip())
            continue

        chunks = []
        total = 0
        try:
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    chunks.append(chunk[: max(0, max_bytes - (total - len(chunk)))])
                    break
                chunks.append(chunk)
        finally:
            resp.close()

        raw_bytes = b"".join(chunks)
        meta = {
            "url": curr,
            "status": resp.status_code,
            "headers": dict(resp.headers),
            "hops": hops,
        }
        if as_bytes:
            return (resp.status_code < 400), meta if resp.status_code < 400 else f"HTTP {resp.status_code}", raw_bytes
        encoding = resp.encoding or "utf-8"
        text = raw_bytes.decode(encoding, errors="replace")
        if resp.status_code >= 400:
            return False, f"HTTP {resp.status_code}", text
        return True, meta, text

    return False, "Too many redirects", b"" if as_bytes else ""


def trace_public_redirects(url: str, headers=None, timeout: int = 8, max_hops: int = 10):
    """Traces HTTP redirects hop-by-hop without executing scripts or crossing into private networks."""
    curr = str(url or "").strip()
    if not curr:
        return False, "Missing URL", []
    req_headers = {"User-Agent": DEFAULT_UA}
    if isinstance(headers, dict):
        req_headers.update(headers)

    hops = []
    for idx in range(max_hops + 1):
        if not awake_engine.is_safe_public_url(curr, resolve_dns=True):
            return False, f"Blocked unsafe hop URL: {curr}", hops
        try:
            r = requests.head(curr, headers=req_headers, timeout=timeout, allow_redirects=False)
            if r.status_code in (405, 403):
                r.close()
                r = requests.get(curr, headers=req_headers, timeout=timeout, allow_redirects=False, stream=True)
        except Exception as e:
            return False, f"Hop {idx + 1} failed: {e}", hops

        try:
            loc = (r.headers.get("Location") or "").strip()
            hops.append({
                "hop": idx + 1,
                "url": curr,
                "status": r.status_code,
                "server": r.headers.get("Server", ""),
                "location": loc,
            })
            if r.status_code in (301, 302, 303, 307, 308) and loc:
                curr = urljoin(curr, loc)
                continue
            return True, curr, hops
        finally:
            r.close()
    return False, "Redirect limit exceeded", hops


def ascii_clean(text: str) -> str:
    """Replaces non-ASCII chars cleanly without raising encoding errors."""
    raw = str(text or "")
    # Normalize common punctuation first before dropping high unicode glyphs
    for src, dst in (("\u2014", "--"), ("\u2013", "-"), ("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2026", "...")):
        raw = raw.replace(src, dst)
    return raw.encode("ascii", errors="ignore").decode("ascii")


def clamp_text(text: str, max_len: int = 1200) -> str:
    s = ascii_clean(text).strip()
    if len(s) <= max_len:
        return s
    return s[: max(0, max_len - 3)] + "..."


def snowflake_timestamp_ms(snowflake_id) -> int:
    sid = int(str(snowflake_id).strip())
    return (sid >> 22) + DISCORD_EPOCH_MS


def discord_cdn_avatar(uid: str, av_hash: str = "", size: int = 1024) -> str:
    clean_uid = str(uid or "").strip()
    h = str(av_hash or "").strip()
    if clean_uid and h:
        ext = "gif" if h.startswith("a_") else "png"
        return f"https://cdn.discordapp.com/avatars/{clean_uid}/{h}.{ext}?size={int(size)}"
    if clean_uid.isdigit():
        return f"https://cdn.discordapp.com/embed/avatars/{(int(clean_uid) >> 22) % 6}.png"
    return "https://cdn.discordapp.com/embed/avatars/0.png"


def discord_cdn_banner(uid: str, banner_hash: str, size: int = 1024) -> str:
    clean_uid = str(uid or "").strip()
    h = str(banner_hash or "").strip()
    if not (clean_uid and h):
        return ""
    ext = "gif" if h.startswith("a_") else "png"
    return f"https://cdn.discordapp.com/banners/{clean_uid}/{h}.{ext}?size={int(size)}"


# ── Saved & Tracked Profiles Vault ─────────────────────────────────────────

def save_profile_record(profile: dict):
    import json as _json
    uid = str((profile or {}).get("user_id") or (profile or {}).get("id") or "").strip()
    if not re.fullmatch(r"\d{15,22}", uid):
        return False, {"error": "Invalid numeric Discord user ID."}

    mutuals = profile.get("mutual_guilds")
    if isinstance(mutuals, (list, dict)):
        mutuals_json = _json.dumps(mutuals)
    else:
        mutuals_json = str(profile.get("mutual_guilds_json") or "[]")

    now = utc_now_str()
    row_dict = {
        "user_id": uid,
        "username": str(profile.get("username") or "").strip()[:120],
        "global_name": str(profile.get("global_name") or "").strip()[:120],
        "avatar_url": str(profile.get("avatar_url") or "").strip()[:500],
        "banner_url": str(profile.get("banner_url") or "").strip()[:500],
        "bio": str(profile.get("bio") or "").strip()[:1000],
        "mutual_guilds_json": mutuals_json[:8000],
        "note": str(profile.get("note") or "").strip()[:500],
        "saved_at": now,
    }
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO saved_profiles (user_id, username, global_name, avatar_url, banner_url, bio, mutual_guilds_json, note, saved_at)
            VALUES (:user_id, :username, :global_name, :avatar_url, :banner_url, :bio, :mutual_guilds_json, :note, :saved_at)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                global_name=excluded.global_name,
                avatar_url=excluded.avatar_url,
                banner_url=excluded.banner_url,
                bio=excluded.bio,
                mutual_guilds_json=excluded.mutual_guilds_json,
                note=CASE WHEN excluded.note != '' THEN excluded.note ELSE saved_profiles.note END,
                saved_at=excluded.saved_at
            """,
            row_dict,
        )
    return True, row_dict


def delete_saved_profile(user_id: str) -> bool:
    uid = str(user_id or "").strip()
    if not uid:
        return False
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM saved_profiles WHERE user_id = ?", (uid,))
        return cur.rowcount > 0


def list_saved_profiles(limit: int = 100) -> list:
    import json as _json
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM saved_profiles ORDER BY saved_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["mutual_guilds"] = _json.loads(d.get("mutual_guilds_json") or "[]")
        except Exception:
            d["mutual_guilds"] = []
        out.append(d)
    return out


def set_track_profile(user_id: str, track: bool = True, snapshot: dict = None):
    uid = str(user_id or "").strip()
    if not re.fullmatch(r"\d{15,22}", uid):
        return False, {"error": "Invalid numeric Discord user ID."}
    snap = snapshot if isinstance(snapshot, dict) else {}
    now = utc_now_str()
    en = 1 if track else 0
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM tracked_profiles WHERE user_id = ?", (uid,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE tracked_profiles
                SET enabled = ?,
                    last_username = COALESCE(NULLIF(?, ''), last_username),
                    last_global_name = COALESCE(NULLIF(?, ''), last_global_name),
                    last_avatar = COALESCE(NULLIF(?, ''), last_avatar),
                    label = COALESCE(NULLIF(?, ''), label),
                    updated_at = ?
                WHERE user_id = ?
                """,
                (
                    en,
                    str(snap.get("username") or "").strip(),
                    str(snap.get("global_name") or "").strip(),
                    str(snap.get("avatar_url") or snap.get("avatar") or "").strip(),
                    str(snap.get("label") or snap.get("username") or "").strip(),
                    now,
                    uid,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO tracked_profiles (user_id, label, last_username, last_global_name, last_avatar, last_status, last_activity, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    str(snap.get("label") or snap.get("global_name") or snap.get("username") or uid).strip(),
                    str(snap.get("username") or "").strip(),
                    str(snap.get("global_name") or "").strip(),
                    str(snap.get("avatar_url") or snap.get("avatar") or "").strip(),
                    str(snap.get("status") or "").strip(),
                    str(snap.get("activity") or "").strip(),
                    en,
                    now,
                ),
            )
        row = conn.execute("SELECT * FROM tracked_profiles WHERE user_id = ?", (uid,)).fetchone()
        return True, dict(row) if row else {"user_id": uid, "enabled": en}


def list_tracked_profiles(only_enabled: bool = False) -> list:
    with get_conn() as conn:
        sql = "SELECT * FROM tracked_profiles"
        if only_enabled:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY updated_at DESC"
        return [dict(r) for r in conn.execute(sql).fetchall()]


def record_profile_change(user_id: str, field: str, old_val: str, new_val: str):
    now = utc_now_str()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO profile_changes (user_id, field, old_val, new_val, detected_at) VALUES (?, ?, ?, ?, ?)",
            (str(user_id), str(field), str(old_val or ""), str(new_val or ""), now),
        )


def check_and_record_profile_diff(
    user_id: str,
    new_username=None,
    new_global_name=None,
    new_avatar=None,
    new_status=None,
    new_activity=None,
) -> list:
    """Checks tracked profile fields; records real changes to profile_changes and returns them."""
    uid = str(user_id or "").strip()
    if not uid:
        return []
    now = utc_now_str()
    diffs = []
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tracked_profiles WHERE user_id = ? AND enabled = 1", (uid,)).fetchone()
        if not row:
            return []
        checks = [
            ("username", "last_username", new_username),
            ("global_name", "last_global_name", new_global_name),
            ("avatar", "last_avatar", new_avatar),
            ("status", "last_status", new_status),
            ("activity", "last_activity", new_activity),
        ]
        updates = {}
        for field_name, col_name, new_val in checks:
            if new_val is None:
                continue
            nv = str(new_val).strip()
            ov = str(row[col_name] or "").strip()
            if nv and nv != ov:
                updates[col_name] = nv
                if ov:
                    diffs.append({"user_id": uid, "field": field_name, "old": ov, "new": nv, "at": now})
                    conn.execute(
                        "INSERT INTO profile_changes (user_id, field, old_val, new_val, detected_at) VALUES (?, ?, ?, ?, ?)",
                        (uid, field_name, ov, nv, now),
                    )
        if updates:
            sets = ", ".join(f"{col} = ?" for col in updates)
            vals = list(updates.values()) + [now, uid]
            conn.execute(f"UPDATE tracked_profiles SET {sets}, updated_at = ? WHERE user_id = ?", vals)
    return diffs


def list_profile_changes(user_id: str = None, limit: int = 60) -> list:
    with get_conn() as conn:
        if user_id:
            rows = conn.execute(
                "SELECT * FROM profile_changes WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (str(user_id), int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM profile_changes ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]
