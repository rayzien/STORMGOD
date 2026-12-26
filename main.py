import json
import os
import random
import subprocess
import sys
import threading
import time
import uuid
from dotenv import load_dotenv

if os.name == "nt":
    os.system("color")  # Enable ANSI colors on Windows

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
# Load environment variables
load_dotenv()
PROJECT_NAME = os.getenv("PROJECT_NAME", "STORM GOD")

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
    WATCHDOG_INSTALLED = True
except ImportError:
    WATCHDOG_INSTALLED = False

try:
    import requests
    import discum
    DEPENDENCIES_INSTALLED = True
except ImportError as e:
    DEPENDENCIES_INSTALLED = False
    DEPENDENCY_ERROR = e

# Project Modules
if DEPENDENCIES_INSTALLED:
    import utility_controller
    import spawner
    import interaction_handler
    import web_server
from utils import (
    DEFAULT_DISCORD_BUILD_NUM,
    DISCORD_USER_AGENT,
    extract_channels_from_session,
    extract_contacts_from_session,
    extract_guilds_from_session,
    extract_user_from_session,
    is_token_key,
    normalize_token,
    patch_discum_types,
    register_discord_client,
    safe_session_user,
    unregister_discord_client,
)


def create_discum_client(token):
    """Instantiate discum.Client with unified Chrome UA/build_num and real X-Fingerprint."""
    raw_build = (os.getenv("DISCORD_BUILD_NUM") or "").strip()
    build_num = int(raw_build) if raw_build.isdigit() else DEFAULT_DISCORD_BUILD_NUM
    return discum.Client(
        token=token,
        build_num=build_num,
        user_agent=DISCORD_USER_AGENT,
        log=False,
    )


def compute_reconnect_delay(failures, uptime_sec=0.0, base=5.0, cap=60.0, jitter_frac=0.2):
    """Exponential reconnect delay with jitter that resets cleanly after healthy sessions."""
    effective_failures = 0 if float(uptime_sec or 0.0) >= 45.0 else max(0, int(failures or 0))
    delay = min(float(cap), float(base) * (2 ** min(effective_failures, 6)))
    jf = max(0.0, float(jitter_frac or 0.0))
    if jf > 0.0:
        delay *= random.uniform(1.0 - jf, 1.0 + jf)
    return max(1.0, round(delay, 3))


def desired_tokens_from_config(config):
    """Returns {slot_id: raw_user_token} for enabled account slots in config without collisions."""
    slots = {}
    seen_tokens = set()
    ordered_keys = sorted(
        (k for k in (config or {}) if is_token_key(k)),
        key=lambda k: (0 if k == "token" else 1, int(k[5:]) if k[5:].isdigit() else 999, k),
    )
    for k in ordered_keys:
        val = normalize_token(config.get(k) if isinstance(config.get(k), str) else "")
        if not val or val == "YOUR_TOKEN_HERE" or val in seen_tokens:
            continue
        suffix = k[len("token"):]
        status_key = "token_status" + suffix
        if str(config.get(status_key, "enabled")).strip().lower() != "enabled":
            continue
        if suffix == "":
            preferred = 1
        elif suffix.isdigit():
            preferred = max(1, int(suffix))
        else:
            preferred = 1
        slot_id = preferred
        while slot_id in slots:
            slot_id += 1
        slots[slot_id] = val
        seen_tokens.add(val)
    return slots


class TokenRuntimeManager:
    """Reconciles live Discord gateway worker threads with config changes."""

    def __init__(self, runner, on_status_change=None, wake_event=None):
        self._runner = runner
        self._on_status_change = on_status_change
        self._wake_event = wake_event
        self._lock = threading.RLock()
        self._slots = {}  # slot_id -> {"token": str, "stop_event": Event, "gateway": obj|None, "auth_failed": bool, "retry_after": float, "failures": int}
        self._configured_count = 0
        self._op8_lock = threading.RLock()
        self._op8_waiters = {}  # nonce -> {"event": Event, "guild_id": str, "members": list}
        self._op8_last = {}  # (tok, gid, q_low) -> timestamp

    def configured_count(self):
        with self._lock:
            return self._configured_count

    def set_gateway(self, slot_id, token, gateway, op8_listener=False):
        should_close = False
        with self._lock:
            entry = self._slots.get(slot_id)
            if entry and entry["token"] == token and not entry["stop_event"].is_set():
                entry["gateway"] = gateway
                entry["op8_listener"] = bool(op8_listener)
            else:
                should_close = gateway is not None
        if should_close:
            try:
                gateway.close()
            except Exception:
                pass

    def update_presence(self, token, status=None, custom_text=None, emoji=None):
        """Broadcasts OP 3 PRESENCE_UPDATE on any active gateway matching token."""
        tok = normalize_token(token)
        if not tok or not status:
            return False
        updated = False
        with self._lock:
            entries = [
                e for e in self._slots.values()
                if e["token"] == tok and not e["stop_event"].is_set() and e.get("gateway") is not None
            ]
        for entry in entries:
            gw = entry["gateway"]
            try:
                activities = []
                if custom_text:
                    act = {"name": "Custom Status", "type": 4, "state": str(custom_text)}
                    if emoji:
                        act["emoji"] = {"name": str(emoji)}
                    activities.append(act)
                payload_status = str(status).strip().lower()
                gw.send({
                    "op": 3,
                    "d": {
                        "since": 0,
                        "activities": activities,
                        "status": payload_status,
                        "afk": payload_status == "idle",
                    },
                })
                updated = True
            except Exception:
                pass
        return updated

    def _active_token_gateways(self, token):
        tok = normalize_token(token)
        if not tok:
            return []
        with self._lock:
            return [
                e.get("gateway") for e in self._slots.values()
                if e.get("token") == tok and not e["stop_event"].is_set() and e.get("gateway") is not None
            ]

    def get_session_guilds(self, token):
        """Returns normalized guild list from active Gateway session memory without REST calls."""
        for gw in self._active_token_gateways(token):
            guilds = extract_guilds_from_session(getattr(gw, "session", None))
            if guilds:
                return guilds
        return []

    def get_session_channels(self, token, guild_id=None):
        """Returns normalized REST-compatible channels from active Gateway session memory."""
        for gw in self._active_token_gateways(token):
            chans = extract_channels_from_session(getattr(gw, "session", None), guild_id=guild_id)
            if chans:
                return chans
        return []

    def get_session_user(self, token):
        """Returns self user + presence/settings from active Gateway session memory."""
        for gw in self._active_token_gateways(token):
            usr = extract_user_from_session(getattr(gw, "session", None))
            if usr and usr.get("id"):
                return usr
        return {}

    def get_session_contacts(self, token):
        """Returns (relationships, dms) from active Gateway session memory."""
        for gw in self._active_token_gateways(token):
            rels, dms = extract_contacts_from_session(getattr(gw, "session", None))
            if rels or dms:
                return rels, dms
        return [], []

    @staticmethod
    def _safe_session_guilds(gw):
        sess = getattr(gw, "session", None)
        if sess is None:
            return {}
        sr = getattr(sess, "settings_ready", None)
        if isinstance(sr, dict) and isinstance(sr.get("guilds"), dict):
            return sr["guilds"]
        try:
            g = getattr(sess, "guilds", None)
            return g if isinstance(g, dict) else {}
        except KeyError:
            return {}

    def ingest_guild_members_chunk(self, chunk_data):
        """Stores GUILD_MEMBERS_CHUNK members in session cache and wakes any waiting OP 8 query."""
        if not isinstance(chunk_data, dict):
            return
        gid = str(chunk_data.get("guild_id") or "")
        members = chunk_data.get("members") or []
        nonce = chunk_data.get("nonce")

        if gid and members:
            with self._lock:
                gws = [e.get("gateway") for e in self._slots.values() if e.get("gateway") is not None]
            for gw in gws:
                sg = self._safe_session_guilds(gw)
                g_obj = sg.get(gid)
                if isinstance(g_obj, dict):
                    md = g_obj.setdefault("members", {})
                    for m in members:
                        if not isinstance(m, dict):
                            continue
                        user = m.get("user") or {}
                        uid = str(user.get("id") or "")
                        if uid:
                            md[uid] = {"user": user, "nick": m.get("nick") or ""}

        if nonce:
            with self._op8_lock:
                waiter = self._op8_waiters.get(nonce)
                if waiter is not None:
                    waiter["members"].extend(m for m in members if isinstance(m, dict))
                    idx = int(chunk_data.get("chunk_index", 0) or 0)
                    cnt = int(chunk_data.get("chunk_count", 1) or 1)
                    if idx + 1 >= cnt:
                        waiter["event"].set()

    def search_guild_members(self, token, guild_ids, query):
        """Reads cached gateway members and, when targeting ONE guild, performs a single gentle OP 8 query."""
        tok = normalize_token(token)
        q_low = str(query or "").strip().lower()
        if not tok or not q_low:
            return []
        with self._lock:
            entries = [
                e for e in self._slots.values()
                if e["token"] == tok and not e["stop_event"].is_set() and e.get("gateway") is not None
            ]
        if not entries:
            return []

        entry0 = entries[0]
        gw = entry0["gateway"]
        has_op8_listener = bool(entry0.get("op8_listener")) or bool(getattr(gw, "_stormgod_op8_listener", False))
        hits = []
        target_ids = list(guild_ids or [])
        session_guilds = self._safe_session_guilds(gw)

        op8_members = []
        # Trigger ONE OP 8 query only when targeting a single guild (never bursts across multiple guilds)
        if len(target_ids) == 1:
            gid_only = str(target_ids[0])
            is_connected = getattr(gw, "connected", False)
            is_ready = getattr(gw, "READY", True)
            if is_connected and is_ready:
                now = time.time()
                cache_k = (tok, gid_only, q_low)
                with self._op8_lock:
                    last_ts = self._op8_last.get(cache_k, 0.0)
                    should_send = (now - last_ts) >= 10.0
                    if should_send:
                        self._op8_last[cache_k] = now
                        nonce = uuid.uuid4().hex[:16]
                        waiter = {"event": threading.Event(), "guild_id": gid_only, "members": []}
                        self._op8_waiters[nonce] = waiter
                    else:
                        nonce = None
                        waiter = None
                if should_send and nonce:
                    try:
                        gw.request.searchGuildMembers(gid_only, query=query, limit=25, presences=False, user_ids=None, nonce=nonce)
                        if has_op8_listener or waiter["event"].is_set():
                            waiter["event"].wait(timeout=2.2)
                        with self._op8_lock:
                            op8_members = list(waiter["members"])
                    except Exception:
                        pass
                    finally:
                        with self._op8_lock:
                            self._op8_waiters.pop(nonce, None)

        for gid in target_ids:
            gid_str = str(gid)
            g_obj = session_guilds.get(gid_str) or {}
            g_name = g_obj.get("name") or gid_str
            members_dict = g_obj.get("members") or {}
            matched_by_uid = {}

            def _add_if_match(mdata, uid_hint=""):
                if not isinstance(mdata, dict):
                    return
                user = mdata.get("user") if isinstance(mdata.get("user"), dict) else {}
                u_id = str(user.get("id") or uid_hint)
                if not u_id:
                    return
                u_name = str(user.get("username") or "").lower()
                g_name_u = str(user.get("global_name") or "").lower()
                nick = str(mdata.get("nick") or "").lower()
                if any(q_low in f for f in (u_id, u_name, g_name_u, nick) if f):
                    matched_by_uid[u_id] = {
                        "user": user or {"id": u_id, "username": mdata.get("username", "unknown"), "global_name": mdata.get("global_name", ""), "avatar": mdata.get("avatar")},
                        "nick": mdata.get("nick") or "",
                    }

            for uid, mdata in members_dict.items():
                _add_if_match(mdata, uid_hint=uid)
            if len(target_ids) == 1 and gid_str == str(target_ids[0]):
                for mdata in op8_members:
                    _add_if_match(mdata)

            if matched_by_uid:
                hits.append((gid_str, g_name, list(matched_by_uid.values())))
        return hits

    def _stop_slot_locked(self, slot_id):
        entry = self._slots.pop(slot_id, None)
        if not entry:
            return
        entry["stop_event"].set()
        gw = entry.get("gateway")
        if gw is not None:
            try:
                gw.close()
            except Exception:
                pass

    def _launch_slot_locked(self, slot_id, token, failures=0):
        stop_ev = threading.Event()
        entry = {
            "token": token,
            "stop_event": stop_ev,
            "gateway": None,
            "op8_listener": False,
            "auth_failed": False,
            "done": False,
            "failures": failures,
            "retry_after": 0.0,
            "started_at": time.time(),
            "disconnected_since": 0.0,
        }
        self._slots[slot_id] = entry

        def _worker():
            auth_failed = False
            try:
                _, auth_failed = self._runner(token, slot_id, stop_ev)
            except Exception:
                auth_failed = False
            finally:
                stop_ev.set()
                with self._lock:
                    cur = self._slots.get(slot_id)
                    if cur is entry:
                        cur["auth_failed"] = bool(auth_failed)
                        cur["done"] = True
                        if not auth_failed:
                            cur["failures"] = failures + 1
                            cur["retry_after"] = time.time() + min(30.0, 2.0 ** min(cur["failures"], 5))
                if self._on_status_change:
                    self._on_status_change(self.configured_count())

        t = threading.Thread(target=_worker, daemon=True)
        entry["thread"] = t
        t.start()

    def reconcile(self, config):
        desired = desired_tokens_from_config(config)
        now = time.time()
        with self._lock:
            self._configured_count = len(desired)
            for slot_id in list(self._slots.keys()):
                cur = self._slots[slot_id]
                want_tok = desired.get(slot_id)
                if want_tok != cur["token"]:
                    self._stop_slot_locked(slot_id)

            for slot_id, tok in desired.items():
                cur = self._slots.get(slot_id)
                if cur is None:
                    self._launch_slot_locked(slot_id, tok)
                elif cur["done"] and not cur["auth_failed"] and now >= cur.get("retry_after", 0.0):
                    failures = cur.get("failures", 0)
                    self._launch_slot_locked(slot_id, tok, failures=failures)

    def check_and_heal_slots(self, max_disconnect_sec=90):
        """Detects stalled or disconnected Discord Gateway slots and triggers clean restart."""
        now = time.time()
        restarted = []
        to_close = []
        with self._lock:
            for slot_id, entry in list(self._slots.items()):
                stop_ev = entry.get("stop_event")
                if entry.get("done") or (stop_ev is not None and stop_ev.is_set()):
                    continue
                th = entry.get("thread")
                gw = entry.get("gateway")
                started_at = float(entry.get("started_at") or now)

                if th is not None and hasattr(th, "is_alive") and not th.is_alive():
                    entry["done"] = True
                    entry["retry_after"] = max(float(entry.get("retry_after") or 0.0), now + 5.0)
                    if stop_ev is not None:
                        stop_ev.set()
                    restarted.append(slot_id)
                    continue

                if gw is not None:
                    is_conn = bool(getattr(gw, "connected", False))
                    if is_conn:
                        entry["disconnected_since"] = 0.0
                    else:
                        disc_since = float(entry.get("disconnected_since") or 0.0)
                        if disc_since <= 0.0:
                            if (now - started_at) >= 30.0:
                                entry["disconnected_since"] = now
                        elif (now - disc_since) >= float(max_disconnect_sec):
                            if stop_ev is not None:
                                stop_ev.set()
                            entry["done"] = True
                            entry["failures"] = int(entry.get("failures", 0)) + 1
                            entry["retry_after"] = now + min(30.0, 2.0 ** min(entry["failures"], 5))
                            to_close.append(gw)
                            restarted.append(slot_id)
                elif (now - started_at) >= float(max_disconnect_sec):
                    if stop_ev is not None:
                        stop_ev.set()
                    entry["done"] = True
                    entry["failures"] = int(entry.get("failures", 0)) + 1
                    entry["retry_after"] = now + min(30.0, 2.0 ** min(entry["failures"], 5))
                    restarted.append(slot_id)

        for gw in to_close:
            try:
                gw.close()
            except Exception:
                pass
        if restarted and self._wake_event is not None:
            self._wake_event.set()
        return restarted

    def stop_all(self):
        with self._lock:
            for slot_id in list(self._slots.keys()):
                self._stop_slot_locked(slot_id)
            self._configured_count = 0

def run_supervisor():
    print(r"""
     ███████╗████████╗██████╗ ███╗   ███╗    ██████╗  ██████╗ ██████╗ 
     ██╔════╝╚══██╔══╝██╔══██╗████╗ ████║    ██╔════╝ ██╔═══██╗██╔══██╗
     ███████╗   ██║   ██████╔╝██╔████╔██║    ██║  ███╗██║   ██║██║  ██║
     ╚════██║   ██║   ██╔══██╗██║╚██╔╝██║    ██║   ██║██║   ██║██║  ██║
     ███████║   ██║   ██║  ██║██║ ╚═╝ ██║    ╚██████╔╝╚██████╔╝██████╔╝
     ╚══════╝   ╚═╝   ╚═╝  ╚═╝╚═╝     ╚═╝     ╚═════╝  ╚═════╝ ╚═════╝ 
    """)
    print(f"[{PROJECT_NAME}] ENGINE OVERRIDE INITIATED... developed by rayzien")


    print(f"[{PROJECT_NAME}] SUPERVISOR MODE: Watchdog is actively monitoring files for seamless updates.")
    
    if not WATCHDOG_INSTALLED or os.environ.get("DOCKER") == "1" or os.environ.get("RENDER") == "true" or "PORT" in os.environ:
        if not WATCHDOG_INSTALLED:
            print(f"[{PROJECT_NAME}] Watchdog not installed — running direct worker mode.")
        else:
            print(f"[{PROJECT_NAME}] Cloud/Docker container detected — running direct single-process worker.")
        main_worker()
        return

    class Reloader(FileSystemEventHandler):
        def __init__(self):
            self.process = None
            self.last_reload = time.time()
            self.start_worker()

        def start_worker(self):
            env = os.environ.copy()
            env["DARK_WORKER"] = "1"
            self.process = subprocess.Popen([sys.executable, __file__], env=env)

        def restart_worker(self):
            if self.process:
                self.process.terminate()
                self.process.wait()
            self.start_worker()

        def on_modified(self, event):
            src = event.src_path or ""
            if any(skip in src for skip in (".venv", "__pycache__", "/downloads/", "/data/")):
                return
            if src.endswith('.py') and time.time() - self.last_reload > 2.0:
                print(f"\n[{PROJECT_NAME}] WATCHDOG: File {os.path.basename(src)} changed. Seamlessly applying updates...")
                self.last_reload = time.time()
                self.restart_worker()

    handler = Reloader()
    observer = Observer()
    root_dir = os.path.dirname(os.path.abspath(__file__))
    observer.schedule(handler, path=root_dir, recursive=False)
    for sub in ("commands", "cogs"):
        sub_path = os.path.join(root_dir, sub)
        if os.path.isdir(sub_path):
            observer.schedule(handler, path=sub_path, recursive=True)
    observer.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"\n[{PROJECT_NAME}] SHUTDOWN SIGNAL RECEIVED.")
        observer.stop()
        if handler.process:
            handler.process.terminate()
    observer.join()

def main_worker():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

    # Dependency Health Check
    if not DEPENDENCIES_INSTALLED:
        print(f"[!] CRITICAL: Missing dependency: {DEPENDENCY_ERROR}")
        print("[!] Please run: pip install -r requirements.txt")
        sys.exit(1)

    patch_discum_types()

    account_lock = threading.Lock()
    connected_accounts = {}  # slot_id -> (stop_event, info_dict)
    wake_event = threading.Event()
    manager_ref = [None]

    def _publish_accounts(configured_count=None):
        if configured_count is None:
            mgr = manager_ref[0]
            configured_count = mgr.configured_count() if mgr else 0
        with account_lock:
            online_list = [item[1] for item in connected_accounts.values()]
        web_server.set_accounts_status(len(online_list), configured_count, online_list)

    def start_instance(token, slot_id, stop_event):
        bot = None
        auth_failed = False
        try:
            web_server.add_log(f"Booting node #{slot_id}...")
            bot = create_discum_client(token)
            register_discord_client(token, bot)
            if stop_event.is_set():
                return None, False

            from commands.voice_engine import VOICE_MANAGER
            VOICE_MANAGER.register_gateway(token, bot)

            def _on_voice_events(resp):
                raw = getattr(resp, "raw", None)
                if isinstance(raw, dict):
                    t_ev = raw.get("t")
                    if t_ev in ("READY", "VOICE_STATE_UPDATE", "VOICE_SERVER_UPDATE"):
                        VOICE_MANAGER.ingest_gateway_event(token, raw)
                    if t_ev in ("PRESENCE_UPDATE", "VOICE_STATE_UPDATE", "GUILD_MEMBER_UPDATE", "USER_UPDATE"):
                        try:
                            from cog_manager import get_cog_manager
                            hook_map = {
                                "PRESENCE_UPDATE": "on_presence_update",
                                "VOICE_STATE_UPDATE": "on_voice_state_update",
                                "GUILD_MEMBER_UPDATE": "on_guild_member_update",
                                "USER_UPDATE": "on_user_update",
                            }
                            d_payload = raw.get("d")
                            if isinstance(d_payload, dict):
                                get_cog_manager().emit_hook(hook_map[t_ev], d_payload, bot, token)
                        except Exception:
                            pass

            def _on_guild_members_chunk(resp):
                if resp.event.guild_members_chunk and manager_ref[0] is not None:
                    d = (getattr(resp, "raw", None) or {}).get("d")
                    if isinstance(d, dict):
                        manager_ref[0].ingest_guild_members_chunk(d)

            def _on_ready(resp):
                if resp.event.ready_supplemental or resp.event.ready:
                    try:
                        user = safe_session_user(bot.gateway)
                        uid = str(user.get("id", ""))
                        if not uid:
                            return
                        av = user.get("avatar")
                        if uid and av:
                            ext = "gif" if str(av).startswith("a_") else "png"
                            avatar_url = f"https://cdn.discordapp.com/avatars/{uid}/{av}.{ext}?size=64"
                        elif uid.isdigit():
                            avatar_url = f"https://cdn.discordapp.com/embed/avatars/{(int(uid) >> 22) % 6}.png"
                        else:
                            avatar_url = "https://cdn.discordapp.com/embed/avatars/0.png"
                        info = {
                            "slot": slot_id,
                            "id": uid,
                            "username": str(user.get("username", f"Account {slot_id}")),
                            "avatar_url": avatar_url,
                            "status": "online",
                        }
                    except Exception:
                        info = {
                            "slot": slot_id,
                            "id": "",
                            "username": f"Account {slot_id}",
                            "avatar_url": "https://cdn.discordapp.com/embed/avatars/0.png",
                            "status": "online",
                        }
                    with account_lock:
                        if stop_event.is_set():
                            return
                        connected_accounts[slot_id] = (stop_event, info)
                    _publish_accounts()
                    web_server.add_log(f"Node #{slot_id} CONNECTED as {info['username']}.")

            bot.gateway.command({"function": _on_ready, "name": "READY"})
            bot.gateway.command({"function": _on_voice_events, "name": "VOICE_EVENTS"})
            bot.gateway.command({"function": _on_guild_members_chunk, "name": "GUILD_MEMBERS_CHUNK"})
            if manager_ref[0] is not None:
                manager_ref[0].set_gateway(slot_id, token, bot.gateway, op8_listener=True)

            if stop_event.is_set():
                return getattr(bot, "gateway", None), False
            interaction_handler.set_bot(bot)
            utility_controller.setup(bot, token)
            spawner.setup(bot, token, stop_event=stop_event)

            web_server.add_log(f"Node #{slot_id} awaiting Discord READY...")
            consecutive_failures = 0
            while not stop_event.is_set():
                attempt_started = time.monotonic()
                bot.gateway._last_close_event = None
                try:
                    bot.gateway.run(auto_reconnect=False)
                except Exception as gw_err:
                    if not stop_event.is_set():
                        web_server.add_log(f"Node #{slot_id} gateway notice: {gw_err}")

                uptime_sec = time.monotonic() - attempt_started
                close_event = getattr(bot.gateway, "_last_close_event", None) or {}
                close_code = close_event.get("code")
                if close_code in (4004, 4013, 4014):
                    reason = close_event.get("reason") or "Authentication or Gateway intent rejected."
                    web_server.add_log(
                        f"Node #{slot_id} rejected by Discord ({close_code}: {reason}). Update with an active user token."
                    )
                    auth_failed = True
                    break

                with account_lock:
                    cur = connected_accounts.get(slot_id)
                    if cur and cur[0] is stop_event:
                        connected_accounts.pop(slot_id, None)
                _publish_accounts()

                if stop_event.is_set():
                    break
                delay = compute_reconnect_delay(consecutive_failures, uptime_sec=uptime_sec)
                consecutive_failures = 1 if uptime_sec >= 45.0 else (consecutive_failures + 1)
                web_server.add_log(f"Node #{slot_id} gateway disconnected; waiting {delay:.1f}s before reconnect.")
                bot.gateway.resetSession()
                stop_event.wait(delay)
        except Exception as e:
            web_server.add_log(f"NODE CRASHED (#{slot_id}): {e}")
        finally:
            try:
                unregister_discord_client(token, bot)
            except Exception:
                pass
            try:
                from commands.voice_engine import VOICE_MANAGER
                VOICE_MANAGER.leave_vc(token)
            except Exception:
                pass
            stop_event.set()
            with account_lock:
                cur = connected_accounts.get(slot_id)
                if cur and cur[0] is stop_event:
                    connected_accounts.pop(slot_id, None)
            _publish_accounts()
        return getattr(bot, "gateway", None), auth_failed

    import signal
    shutdown_event = threading.Event()

    # Ensure writable runtime directories exist even on fresh Docker/Render containers
    root_dir = os.path.dirname(os.path.abspath(__file__))
    for rel_dir in ("data", "downloads", "messages"):
        os.makedirs(os.path.join(root_dir, rel_dir), exist_ok=True)

    # 1. Start Dashboard
    is_cloud = os.environ.get("RENDER") == "true" or os.environ.get("DOCKER") == "1" or "PORT" in os.environ
    http_port = int(os.environ.get("PORT") or 8085)
    ws_port_env = (os.environ.get("WS_PORT") or "").strip()
    ws_port = int(ws_port_env) if ws_port_env else (0 if os.environ.get("RENDER") == "true" else 8086)
    web_server.start_server(http_port=http_port, ws_port=ws_port, open_browser=not is_cloud)

    # 2. Read Configuration & Reconcile Live User Token Slots
    manager = TokenRuntimeManager(runner=start_instance, on_status_change=_publish_accounts, wake_event=wake_event)
    manager_ref[0] = manager
    web_server.set_config_change_callback(lambda _cfg: wake_event.set())
    web_server.set_presence_update_callback(manager.update_presence)
    web_server.set_gateway_search_callback(manager.search_guild_members)
    web_server.set_gateway_guilds_callback(manager.get_session_guilds)
    web_server.set_gateway_channels_callback(manager.get_session_channels)
    web_server.set_gateway_user_callback(manager.get_session_user)

    import awake_engine
    awake_engine.AWAKE_MANAGER.attach_broadcast(
        lambda snap: web_server._broadcast(json.dumps({"type": "awake_status", "data": snap}))
    )
    awake_engine.AWAKE_MANAGER.start(runtime_manager=manager)

    def _handle_sig(_signum, _frame):
        shutdown_event.set()
        wake_event.set()

    for _sig_name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, _sig_name):
            try:
                signal.signal(getattr(signal, _sig_name), _handle_sig)
            except Exception:
                pass

    import supabase_db
    config = web_server.read_config()
    if supabase_db.is_enabled():
        last_ok_fn = getattr(supabase_db, "last_fetch_ok", None)
        fetch_ok = bool(last_ok_fn()) if callable(last_ok_fn) else True
        cfg_source = (
            f"Supabase {supabase_db.TABLE_CONFIG}"
            if fetch_ok
            else f"Supabase {supabase_db.TABLE_CONFIG} — fetch failed/fallback"
        )
    elif os.path.exists(os.path.join(root_dir, "config.txt")):
        cfg_source = "config.txt"
    else:
        cfg_source = "env/cloud"
    print(f"[{PROJECT_NAME}] [CONFIG SYNCED] Loaded configuration ({cfg_source})")

    desired = desired_tokens_from_config(config)
    _publish_accounts(len(desired))
    if not desired:
        if supabase_db.is_enabled() and not getattr(supabase_db, "last_fetch_ok", lambda: True)():
            web_server.add_log("Supabase storm_config fetch failed — verify SUPABASE_URL, SUPABASE_SECRET_KEY, and supabase_schema.sql.")
            print(f"[{PROJECT_NAME}] Failed to read Supabase storm_config — check SUPABASE_URL/SUPABASE_SECRET_KEY and schema.")
        elif supabase_db.is_enabled():
            web_server.add_log("No valid token in Supabase storm_config (or all accounts on HOLD). Add key='token' in storm_config or use Profiles.")
            print(f"[{PROJECT_NAME}] Waiting for active user token in Supabase storm_config or Web UI...")
        else:
            web_server.add_log("No valid token configured or all accounts are on HOLD! Open the dashboard Profiles/Settings tab to set your user token.")
            print(f"[{PROJECT_NAME}] Waiting for user token to be configured in config.txt or Web UI...")
    else:
        web_server.add_log(f"Detected {len(desired)} token account(s). Launching STORMGOD engine instances...")
        web_server.add_log("[*] Support STORMGOD development! Check the Premium tab.")

    manager.reconcile(config)

    try:
        while not shutdown_event.is_set():
            wake_event.wait(2.0)
            if shutdown_event.is_set():
                break
            wake_event.clear()
            latest_cfg = web_server.read_config()
            manager.reconcile(latest_cfg)
            _publish_accounts(manager.configured_count())
    except KeyboardInterrupt:
        pass
    finally:
        try:
            awake_engine.AWAKE_MANAGER.stop()
        except Exception:
            pass
        web_server.set_gateway_search_callback(None)
        web_server.set_gateway_guilds_callback(None)
        web_server.set_gateway_channels_callback(None)
        web_server.set_gateway_user_callback(None)
        web_server.set_presence_update_callback(None)
        manager.stop_all()
        if shutdown_event.is_set():
            sys.exit(0)

if __name__ == "__main__":
    if os.environ.get("DARK_WORKER") == "1":
        main_worker()
    else:
        run_supervisor()
