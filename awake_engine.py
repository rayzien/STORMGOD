"""
awake_engine.py — Multi-layer Always-Awake reliability system for STORM GOD.

Keeps STORM GOD responsive across:
  1. Cloud web hosts (Render external HTTP /healthz self-pinger + proxy Host auto-discovery)
  2. Discord Gateway WebSockets (stalled/disconnected slot watchdog -> automatic reconnect)
  3. Supabase Free Tier (periodic lightweight storm_config heartbeat)
  4. Local Windows hosts (optional SetThreadExecutionState sleep prevention)
"""
import ipaddress
import os
import re
import socket
import threading
import time
from urllib.parse import urlparse

import requests

from utils import PROJECT_NAME, read_config

DEFAULT_INTERVAL_SEC = 480       # 8 min (well under Render 15 min free-tier sleep window)
MIN_INTERVAL_SEC = 60
MAX_INTERVAL_SEC = 840
GATEWAY_CHECK_INTERVAL_SEC = 30
DEFAULT_GATEWAY_STALE_SEC = 90
DB_KEEPALIVE_INTERVAL_SEC = 21600  # 6 hours

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_BANNED_HOSTS = {"localhost", "localhost.localdomain", "metadata.google.internal", "metadata"}
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


def _clamp_interval(raw_val, default=DEFAULT_INTERVAL_SEC):
    try:
        val = int(float(str(raw_val).strip()))
    except (TypeError, ValueError):
        return default
    return max(MIN_INTERVAL_SEC, min(MAX_INTERVAL_SEC, val))


def _is_disallowed_ip(ip_obj):
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    if mapped is not None:
        return _is_disallowed_ip(mapped)
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
        return True
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _resolve_host_ips(host):
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return [info[4][0].split("%", 1)[0] for info in infos if info and len(info) >= 5 and info[4]]


def is_safe_public_url(raw_url, resolve_dns=False):
    """Validates HTTP(S) URL and blocks loopback, link-local, CGNAT, metadata, private targets, and privileged non-web ports."""
    raw = str(raw_url or "").strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00", " ")):
        return False
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    if not parsed.netloc or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and port not in (80, 443) and port < 1024:
        return False
    host = parsed.hostname.strip().rstrip(".").lower()
    if not host or host in _BANNED_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        return False

    try:
        ip_obj = ipaddress.ip_address(host)
        return not _is_disallowed_ip(ip_obj)
    except ValueError:
        pass

    if not re.match(r"^[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)+$", host):
        return False

    if resolve_dns:
        try:
            addrs = _resolve_host_ips(host)
            if not addrs:
                return False
            for addr in addrs:
                if _is_disallowed_ip(ipaddress.ip_address(addr)):
                    return False
        except (OSError, ValueError):
            return False
    return True


def _normalize_health_url(base_url):
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.path or parsed.path == "/":
        return f"{raw}/healthz"
    return raw


def _is_cloud_container():
    return (
        os.environ.get("RENDER", "").strip().lower() == "true"
        or os.environ.get("DOCKER", "").strip() == "1"
    )


class AwakeManager:
    """Coordinates Render self-pinging, Discord Gateway health checks, Supabase heartbeat, and OS awake policy."""

    def __init__(self):
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread = None
        self._runtime_manager = None
        self._broadcast_cb = None
        self._learned_public_url = ""
        self._last_http_ping_ts = 0.0
        self._last_db_ping_ts = 0.0
        self._last_gw_check_ts = 0.0
        self.set_execution_state_fn = None

        self._stats = {
            "ping_count": 0,
            "ping_fail_count": 0,
            "last_ping_at": "",
            "last_ping_ts": 0.0,
            "last_ping_ok": None,
            "last_ping_status": 0,
            "last_ping_latency_ms": 0,
            "last_ping_error": "",
            "last_ping_url": "",
            "last_db_ping_at": "",
            "last_db_ok": None,
            "last_db_error": "",
            "gateway_checks": 0,
            "gateway_restarts": 0,
            "last_gateway_restart_at": "",
            "history": [],
        }

    def _record_event(self, kind, detail, ok=True):
        ts_str = time.strftime("%H:%M:%S")
        with self._lock:
            self._stats["history"].insert(0, {
                "time": ts_str,
                "kind": str(kind).upper(),
                "detail": str(detail)[:140],
                "ok": bool(ok),
            })
            if len(self._stats["history"]) > 20:
                self._stats["history"].pop()

    def attach_runtime_manager(self, runtime_manager):
        with self._lock:
            self._runtime_manager = runtime_manager

    def attach_broadcast(self, callback):
        with self._lock:
            self._broadcast_cb = callback

    def _emit_status(self):
        cb = self._broadcast_cb
        if callable(cb):
            try:
                cb(self.status_snapshot())
            except Exception:
                pass

    def observe_request_host(self, host_header, scheme="https"):
        raw_host = str(host_header or "").strip()
        if not raw_host or any(c in raw_host for c in ("\r", "\n", "/", " ", "\\")):
            return False
        proto = "https" if (_is_cloud_container() or str(scheme or "").lower() == "https") else "http"
        candidate = f"{proto}://{raw_host}/healthz"
        if not is_safe_public_url(candidate):
            return False
        with self._lock:
            if self._learned_public_url:
                return False
            self._learned_public_url = candidate
        return True

    def resolve_target_url(self, cfg=None):
        conf = cfg if isinstance(cfg, dict) else read_config()
        candidates = [
            conf.get("keep_alive_url", ""),
            os.environ.get("KEEP_ALIVE_URL", ""),
            os.environ.get("RENDER_EXTERNAL_URL", ""),
        ]
        render_host = (os.environ.get("RENDER_EXTERNAL_HOSTNAME") or "").strip()
        if render_host:
            candidates.append(f"https://{render_host}/healthz")
        candidates.append(os.environ.get("PUBLIC_BASE_URL", ""))
        with self._lock:
            if self._learned_public_url:
                candidates.append(self._learned_public_url)

        for cand in candidates:
            norm = _normalize_health_url(cand)
            if norm and is_safe_public_url(norm):
                return norm
        return ""

    def ping_http_now(self, url_override=None):
        target = _normalize_health_url(url_override) if url_override else self.resolve_target_url()
        now_iso = time.strftime("%H:%M:%S")
        if not target or not is_safe_public_url(target, resolve_dns=True):
            err = "No valid public keep-alive URL configured or DNS validation rejected target."
            with self._lock:
                self._last_http_ping_ts = time.time()
                self._stats["last_ping_at"] = now_iso
                self._stats["last_ping_ts"] = self._last_http_ping_ts
                self._stats["last_ping_ok"] = False
                self._stats["last_ping_status"] = 0
                self._stats["last_ping_error"] = err
                self._stats["last_ping_url"] = target or ""
            self._record_event("HTTP", f"Rejected URL: {target or '(none)'}", ok=False)
            self._emit_status()
            return {"ok": False, "url": target or "", "status_code": 0, "latency_ms": 0, "error": err, "ts": now_iso}

        t0 = time.time()
        try:
            resp = requests.get(
                target,
                headers={"User-Agent": "STORMGOD-Awake/1.0", "Accept": "application/json"},
                timeout=10,
                allow_redirects=False,
            )
            lat_ms = int((time.time() - t0) * 1000)
            ok = 200 <= int(resp.status_code) < 400
            err_msg = "" if ok else f"HTTP {resp.status_code}"
            with self._lock:
                self._last_http_ping_ts = time.time()
                self._stats["ping_count"] += 1
                if not ok:
                    self._stats["ping_fail_count"] += 1
                self._stats["last_ping_at"] = now_iso
                self._stats["last_ping_ts"] = time.time()
                self._stats["last_ping_ok"] = ok
                self._stats["last_ping_status"] = int(resp.status_code)
                self._stats["last_ping_latency_ms"] = lat_ms
                self._stats["last_ping_error"] = err_msg
                self._stats["last_ping_url"] = target
            self._record_event("HTTP", f"{resp.status_code} ({lat_ms}ms) -> {target}", ok=ok)
            self._emit_status()
            return {"ok": ok, "url": target, "status_code": int(resp.status_code), "latency_ms": lat_ms, "error": err_msg, "ts": now_iso}
        except Exception as exc:
            lat_ms = int((time.time() - t0) * 1000)
            err_msg = str(exc)[:140]
            with self._lock:
                self._last_http_ping_ts = time.time()
                self._stats["ping_count"] += 1
                self._stats["ping_fail_count"] += 1
                self._stats["last_ping_at"] = now_iso
                self._stats["last_ping_ts"] = time.time()
                self._stats["last_ping_ok"] = False
                self._stats["last_ping_status"] = 0
                self._stats["last_ping_latency_ms"] = lat_ms
                self._stats["last_ping_error"] = err_msg
                self._stats["last_ping_url"] = target
            self._record_event("HTTP", f"Ping failed ({err_msg})", ok=False)
            self._emit_status()
            return {"ok": False, "url": target, "status_code": 0, "latency_ms": lat_ms, "error": err_msg, "ts": now_iso}

    def ping_supabase_now(self):
        import supabase_db
        now_iso = time.strftime("%H:%M:%S")
        if not supabase_db.is_enabled():
            return {"ok": False, "enabled": False, "error": "Supabase disabled", "ts": now_iso}
        try:
            ok = bool(supabase_db.ping_health())
            err = "" if ok else "Supabase query returned non-200"
            with self._lock:
                self._last_db_ping_ts = time.time()
                self._stats["last_db_ping_at"] = now_iso
                self._stats["last_db_ok"] = ok
                self._stats["last_db_error"] = err
            self._record_event("SUPABASE", "Heartbeat OK" if ok else "Heartbeat failed", ok=ok)
            self._emit_status()
            return {"ok": ok, "enabled": True, "error": err, "ts": now_iso}
        except Exception as exc:
            err = str(exc)[:140]
            with self._lock:
                self._last_db_ping_ts = time.time()
                self._stats["last_db_ping_at"] = now_iso
                self._stats["last_db_ok"] = False
                self._stats["last_db_error"] = err
            self._record_event("SUPABASE", f"Error: {err}", ok=False)
            self._emit_status()
            return {"ok": False, "enabled": True, "error": err, "ts": now_iso}

    def check_gateway_health(self):
        mgr = self._runtime_manager
        if mgr is None or not hasattr(mgr, "check_and_heal_slots"):
            return []
        try:
            restarted = mgr.check_and_heal_slots(max_disconnect_sec=DEFAULT_GATEWAY_STALE_SEC)
            now_iso = time.strftime("%H:%M:%S")
            with self._lock:
                self._last_gw_check_ts = time.time()
                self._stats["gateway_checks"] += 1
                if restarted:
                    self._stats["gateway_restarts"] += len(restarted)
                    self._stats["last_gateway_restart_at"] = now_iso
            if restarted:
                self._record_event("GATEWAY", f"Restarted stalled slot(s): {restarted}", ok=True)
                self._emit_status()
            return restarted
        except Exception as exc:
            self._record_event("GATEWAY", f"Watchdog error: {str(exc)[:100]}", ok=False)
            self._emit_status()
            return []

    def apply_os_sleep_policy(self, prevent_sleep=None, platform_name=None):
        plat = platform_name or os.name
        if plat != "nt" or _is_cloud_container():
            return False
        if prevent_sleep is None:
            cfg = read_config()
            prevent_sleep = str(cfg.get("awake_prevent_sleep", "false")).strip().lower() == "true"
        flags = (_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED) if prevent_sleep else _ES_CONTINUOUS
        try:
            fn = self.set_execution_state_fn
            if fn is None:
                import ctypes
                fn = ctypes.windll.kernel32.SetThreadExecutionState
            fn(flags)
            return True
        except Exception:
            return False

    def is_enabled(self, cfg=None):
        conf = cfg if isinstance(cfg, dict) else read_config()
        raw = str(conf.get("awake_enabled", "true")).strip().lower()
        return raw not in ("false", "0", "off", "no", "disabled")

    def get_interval_sec(self, cfg=None):
        conf = cfg if isinstance(cfg, dict) else read_config()
        return _clamp_interval(conf.get("awake_interval_sec", DEFAULT_INTERVAL_SEC))

    def status_snapshot(self):
        cfg = read_config()
        enabled = self.is_enabled(cfg)
        interval_sec = self.get_interval_sec(cfg)
        prevent_sleep = str(cfg.get("awake_prevent_sleep", "false")).strip().lower() == "true"
        keep_alive_url = str(cfg.get("keep_alive_url", "") or "").strip()
        target_url = self.resolve_target_url(cfg)
        with self._lock:
            running = bool(self._thread and self._thread.is_alive() and not self._stop_event.is_set())
            snap = {
                "enabled": enabled,
                "running": running,
                "interval_sec": interval_sec,
                "keep_alive_url": keep_alive_url,
                "resolved_target_url": target_url,
                "learned_public_url": self._learned_public_url,
                "prevent_sleep": prevent_sleep,
                "cloud_mode": _is_cloud_container(),
                **{k: (list(v) if isinstance(v, list) else v) for k, v in self._stats.items()},
            }
        return snap

    def trigger_wake_cycle(self):
        self._wake_event.set()

    def start(self, runtime_manager=None):
        with self._lock:
            if runtime_manager is not None:
                self._runtime_manager = runtime_manager
            if self._thread and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(target=self._run_loop, name="storm-awake-daemon", daemon=True)
            self._thread.start()
            print(f"[{PROJECT_NAME}] [AWAKE] Always-Awake daemon started.")

    def stop(self):
        self._stop_event.set()
        self._wake_event.set()
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)

    def _run_loop(self):
        try:
            while not self._stop_event.is_set():
                try:
                    cfg = read_config()
                    enabled = self.is_enabled(cfg)
                    interval_sec = self.get_interval_sec(cfg)
                    self.apply_os_sleep_policy(
                        prevent_sleep=(enabled and str(cfg.get("awake_prevent_sleep", "false")).strip().lower() == "true")
                    )

                    if enabled:
                        now = time.time()
                        if (now - self._last_gw_check_ts) >= GATEWAY_CHECK_INTERVAL_SEC:
                            self.check_gateway_health()
                        if (now - self._last_http_ping_ts) >= interval_sec:
                            if self.resolve_target_url(cfg):
                                self.ping_http_now()
                            else:
                                self._last_http_ping_ts = now
                        if (now - self._last_db_ping_ts) >= DB_KEEPALIVE_INTERVAL_SEC:
                            import supabase_db
                            if supabase_db.is_enabled():
                                self.ping_supabase_now()
                            else:
                                self._last_db_ping_ts = now
                except Exception as exc:
                    print(f"[{PROJECT_NAME}] [AWAKE] Loop warning: {exc}")

                self._wake_event.wait(timeout=15.0)
                self._wake_event.clear()
        finally:
            try:
                self.apply_os_sleep_policy(prevent_sleep=False)
            except Exception:
                pass


AWAKE_MANAGER = AwakeManager()
