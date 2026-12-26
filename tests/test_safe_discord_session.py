import base64
import json
import threading
import time
from http.server import HTTPServer
from types import SimpleNamespace
import urllib.request

import pytest

import main
import supabase_db
import utils
import web_server
from cogs import suser as suser_cog


def test_utils_registers_session_headers_and_routes_through_bot_session(tmp_path, monkeypatch):
    from requests.structures import CaseInsensitiveDict

    tok = "iso.session.tok.1"
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))

    seen_session_calls = []

    class _FakeSession:
        def __init__(self):
            self.headers = CaseInsensitiveDict({
                "User-Agent": utils.DISCORD_USER_AGENT,
                "X-Super-Properties": "custom_super_props_123",
                "X-Fingerprint": "fp.session.999",
            })

        def request(self, method, url, headers=None, params=None, json=None, timeout=None, **kwargs):
            seen_session_calls.append((method, url, dict(headers or {}), params))
            return SimpleNamespace(
                status_code=200,
                text='[{"id":"111","name":"Session Guild"}]',
                headers={"Content-Type": "application/json"},
                json=lambda: [{"id": "111", "name": "Session Guild"}],
            )

    fake_bot = SimpleNamespace(
        s=_FakeSession(),
        gateway=SimpleNamespace(
            session=SimpleNamespace(
                settings_ready={
                    "user": {
                        "id": "555666777888999",
                        "username": "storm_safe",
                        "global_name": "Storm Safe",
                    }
                }
            )
        ),
    )

    utils.self_info_cache.pop(tok, None)
    utils.register_discord_client(tok, fake_bot)
    try:
        hdrs = utils.discord_api_headers(tok)
        assert hdrs["X-Fingerprint"] == "fp.session.999"
        assert hdrs["X-Super-Properties"] == "custom_super_props_123"
        assert "Sec-Ch-Ua" in hdrs and hdrs["Sec-Fetch-Mode"] == "cors"

        # discord_http_request must reuse bot.s session (preserving cookies + X-Fingerprint)
        resp = utils.discord_http_request("GET", "https://discord.com/api/v9/users/@me/guilds", tok)
        assert resp.status_code == 200
        assert len(seen_session_calls) == 1
        assert seen_session_calls[0][2]["X-Fingerprint"] == "fp.session.999"

        # get_self_info must read Gateway user directly with zero REST calls
        import requests as _req
        monkeypatch.setattr(_req, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("REST /users/@me called!")))
        me = utils.get_self_info(tok)
        assert me["id"] == "555666777888999"
        assert me["username"] == "storm_safe"
    finally:
        utils.unregister_discord_client(tok, fake_bot)
        utils.self_info_cache.pop(tok, None)


def test_runtime_manager_extracts_guilds_channels_user_and_contacts_from_gateway():
    mgr = main.TokenRuntimeManager(runner=lambda *a: (None, False))
    tok = "gw.extract.tok"

    class _FakeSession:
        def __init__(self):
            self.settings_ready = {
                "user": {
                    "id": "100200300400",
                    "username": "gwuser",
                    "global_name": "GW User",
                    "avatar": "av_1",
                    "bio": "Hello from GW",
                    "accent_color": 0xFF0040,
                },
                "user_settings": {
                    "status": "dnd",
                    "custom_status": {"text": "Safe Mode", "emoji_name": ""},
                },
                "guilds": {
                    "111": {
                        "id": "111",
                        "name": "Alpha Guild",
                        "icon": "ico1",
                        "member_count": 42,
                        "channels": {
                            "c1": {"id": "c1", "name": "general", "type": "guild_text", "position": 1},
                            "c2": {"id": "c2", "name": "Lounge", "type": "guild_voice", "position": 2},
                        },
                    },
                    "222": {
                        "id": "222",
                        "properties": {"name": "Beta Nested", "icon": "ico2"},
                        "channels": {
                            "c3": {"id": "c3", "name": "forum", "type": "guild_forum", "position": 0},
                        },
                    },
                    "333": {
                        "id": "333",
                        "name": "Removed Server",
                        "removed": True,
                        "channels": {},
                    },
                },
                "relationships": {
                    "901": {"id": "901", "type": "friend", "username": "alice_friend", "global_name": "Alice"},
                },
                "private_channels": {
                    "dm1": {
                        "id": "dm1",
                        "type": "dm",
                        "recipients": {"902": {"id": "902", "username": "dm_pal", "global_name": "DM Pal"}},
                    }
                },
            }

    fake_gw = SimpleNamespace(connected=True, READY=True, session=_FakeSession())
    with mgr._lock:
        mgr._slots[1] = {
            "token": tok,
            "stop_event": threading.Event(),
            "gateway": fake_gw,
            "op8_listener": True,
            "auth_failed": False,
            "done": False,
            "failures": 0,
            "retry_after": 0.0,
        }

    guilds = mgr.get_session_guilds(tok)
    assert [g["id"] for g in guilds] == ["111", "222"]
    assert guilds[1]["name"] == "Beta Nested"
    assert guilds[0]["source"] == "gateway"

    chans = mgr.get_session_channels(tok, "111")
    by_id = {c["id"]: c for c in chans}
    assert by_id["c1"]["type"] == 0 and by_id["c1"]["name"] == "general"
    assert by_id["c2"]["type"] == 2 and by_id["c2"]["name"] == "Lounge"

    chans_beta = mgr.get_session_channels(tok, "222")
    assert chans_beta[0]["type"] == 15

    user_info = mgr.get_session_user(tok)
    assert user_info["id"] == "100200300400"
    assert user_info["presence_status"] == "dnd"
    assert user_info["custom_status"]["text"] == "Safe Mode"

    rels, dms = mgr.get_session_contacts(tok)
    assert rels[0]["user"]["username"] == "alice_friend"
    assert dms[0]["recipients"][0]["username"] == "dm_pal"


def test_web_server_guilds_channels_me_and_all_channels_use_gateway_and_block_unsafe_rest(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=gw.only.tok\nsafe_rest_mode=true\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")
    web_server._invalidate_discord_cache()

    rest_calls = []
    import requests as _req
    monkeypatch.setattr(_req, "get", lambda url, **k: (rest_calls.append(url), SimpleNamespace(status_code=500, text="REST should not run", json=lambda: {}))[1])
    monkeypatch.setattr(_req, "request", lambda method, url, **k: (rest_calls.append(url), SimpleNamespace(status_code=500, text="REST should not run", json=lambda: {}))[1])

    # Phase A: Active Gateway callbacks serve guilds, channels, all_channels, and /me with 0 REST hits
    web_server.set_gateway_guilds_callback(lambda t: [{"id": "777", "name": "Gateway Guild", "icon": None, "source": "gateway"}])
    web_server.set_gateway_channels_callback(lambda t, gid: [{"id": "888", "name": "bot-cmds", "type": 0, "guild_id": str(gid)}])
    web_server.set_gateway_user_callback(lambda t: {"id": "555", "username": "gw_owner", "global_name": "GW Owner", "presence_status": "online", "bio": "Safe"})

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/guilds?refresh=1", timeout=5) as resp:
            guilds = json.loads(resp.read().decode("utf-8"))
        assert guilds[0]["id"] == "777"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/channels?guild_id=777", timeout=5) as resp:
            chans = json.loads(resp.read().decode("utf-8"))
        assert chans[0]["id"] == "888" and chans[0]["type"] == 0

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/all_channels", timeout=5) as resp:
            all_ch = json.loads(resp.read().decode("utf-8"))
        assert all_ch["ok"] is True and all_ch["channels"][0]["id"] == "888"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/me", timeout=5) as resp:
            me = json.loads(resp.read().decode("utf-8"))
        assert me["username"] == "gw_owner"
        assert rest_calls == []

        # Phase B: Even after memory cache invalidation, snapshot keeps serving Gateway guilds with 0 REST
        web_server._invalidate_discord_cache()
        web_server.set_gateway_guilds_callback(lambda t: [])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/guilds?refresh=1", timeout=5) as resp:
            snap_guilds = json.loads(resp.read().decode("utf-8"))
        assert isinstance(snap_guilds, list) and snap_guilds[0]["id"] == "777"

        # Phase C: Fresh uncached token with empty Gateway MUST be blocked when safe_rest_mode=true (without force_rest=1)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/guilds?token=safe.cold.tok&refresh=1", timeout=5) as resp:
            blocked = json.loads(resp.read().decode("utf-8"))
        assert isinstance(blocked, dict) and blocked.get("safe_mode") is True and "safe" in blocked.get("error", "").lower()
        assert rest_calls == []

        # Phase D: Explicit force_rest=1 triggers 401 circuit breaker so second attempt never touches REST again
        rest_attempts = []
        monkeypatch.setattr(_req, "get", lambda url, **k: (rest_attempts.append(url), SimpleNamespace(status_code=401, text='{"message":"Unauthorized"}', json=lambda: {"message": "Unauthorized"}))[1])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/guilds?token=bad.cold.tok&refresh=1&force_rest=1", timeout=5) as resp:
            first_401 = json.loads(resp.read().decode("utf-8"))
        assert "401" in first_401.get("error", "")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/guilds?token=bad.cold.tok&refresh=1&force_rest=1", timeout=5) as resp:
            circuit = json.loads(resp.read().decode("utf-8"))
        assert circuit.get("safe_mode") is True and "paused" in circuit.get("error", "").lower()
        assert len(rest_attempts) == 1
    finally:
        web_server.set_gateway_guilds_callback(None)
        web_server.set_gateway_channels_callback(None)
        web_server.set_gateway_user_callback(None)
        web_server._invalidate_discord_cache()
        server.shutdown()
        server.server_close()


def test_suser_and_emoji_prefer_gateway_guilds_without_rest(monkeypatch):
    from commands import emoji_commands

    suser_cog.clear_search_caches()
    tok = "suser.gw.tok"

    class _FakeBot:
        s = None
        gateway = SimpleNamespace(
            session=SimpleNamespace(
                settings_ready={
                    "guilds": {
                        "501": {"id": "501", "name": "Gateway Server One", "emojis": {"901": {"id": "901", "name": "fire", "animated": False}}},
                    },
                    "relationships": {
                        "701": {"id": "701", "type": "friend", "username": "safe_friend", "global_name": "Safe Friend"},
                    },
                    "private_channels": {},
                }
            )
        )

    bot = _FakeBot()
    utils.register_discord_client(tok, bot)
    import requests as _req
    monkeypatch.setattr(_req, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("REST called unexpectedly!")))
    try:
        guilds, status, _ = suser_cog._fetch_guilds(tok)
        assert status == 200 and guilds == [{"id": "501", "name": "Gateway Server One"}]

        hits = suser_cog._search_relationships_and_dms(tok, "safe_friend")
        assert len(hits) == 1 and hits[0][2][0]["user"]["id"] == "701"

        em_guilds = emoji_commands._get_user_guilds(tok)
        assert em_guilds[0]["id"] == "501"
    finally:
        utils.unregister_discord_client(tok, bot)
        suser_cog.clear_search_caches()


def test_frontend_safe_mode_toggle_and_no_page_load_rest_bursts():
    with open("pages/settings.html", "r", encoding="utf-8") as f:
        settings_html = f.read()
    with open("common/common.js", "r", encoding="utf-8") as f:
        common_js = f.read()
    with open("pages/history.html", "r", encoding="utf-8") as f:
        history_html = f.read()

    assert 'id="safeRestSwitch"' in settings_html
    assert "if (document.getElementById('home-suser-scope-mode')) loadHomeSearchGuilds(false, true);" in common_js or (
        "loadHomeSearchGuilds" in common_js and "cache_only=1" in common_js
    )
    assert "/api/discord/all_channels" in history_html
    assert "guilds.slice(0, 8)" not in history_html


def test_discord_http_request_enforces_timeout_cooldown_and_circuit_protection(monkeypatch):
    import requests as _req

    tok = "ctrl.http.tok"
    utils.clear_discord_rest_state(tok)
    seen = []

    def _fake_get(url, headers=None, timeout=None, **kwargs):
        seen.append({"url": url, "timeout": timeout})
        if len(seen) == 1:
            return SimpleNamespace(
                status_code=429,
                headers={"Retry-After": "0.25"},
                text='{"retry_after": 0.25}',
                json=lambda: {"retry_after": 0.25},
            )
        if "trigger-auth-fail" in url:
            return SimpleNamespace(status_code=401, headers={}, text='{"message":"Unauthorized"}', json=lambda: {"message": "Unauthorized"})
        return SimpleNamespace(status_code=200, headers={}, text="{}", json=lambda: {})

    monkeypatch.setattr(_req, "get", _fake_get)
    try:
        # 1. Default finite timeout must be injected even when caller omits timeout
        r1 = utils.discord_http_request("GET", "https://discord.com/api/v9/users/@me", tok)
        assert r1.status_code == 429
        assert seen[0]["timeout"] is not None and float(seen[0]["timeout"]) > 0

        # 2. Global 429 cooldown must be recorded and short-circuit immediately when max_wait=0
        assert utils.get_discord_rest_cooldown(tok) > 0.0
        r_blocked_429 = utils.discord_http_request(
            "GET",
            "https://discord.com/api/v9/users/@me",
            tok,
            respect_cooldown=True,
            max_wait=0.0,
        )
        assert r_blocked_429.status_code == 429
        assert len(seen) == 1  # No extra REST hit while cooldown active

        # 3. Clearing cooldown allows a 401 call, which arms the global auth circuit breaker
        utils.clear_discord_rest_state(tok)
        r_401 = utils.discord_http_request("GET", "https://discord.com/api/v9/trigger-auth-fail", tok)
        assert r_401.status_code == 401
        assert utils.is_discord_rest_circuit_open(tok) is True

        r_blocked_auth = utils.discord_http_request(
            "GET",
            "https://discord.com/api/v9/users/@me/guilds",
            tok,
            respect_circuit=True,
        )
        assert r_blocked_auth.status_code == 401
        assert len(seen) == 2  # No REST hit after 401 circuit opened
    finally:
        utils.clear_discord_rest_state(tok)


def test_emoji_and_srvbackup_use_gateway_and_abort_on_401_or_deadline(tmp_path, monkeypatch):
    import sys
    import cog_manager
    import supabase_db
    from commands import emoji_commands

    emoji_commands.EMOJI_CACHE.clear()
    tok = "ctrl.bulk.tok"
    utils.clear_discord_rest_state(tok)
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text("token=ctrl.bulk.tok\nsafe_rest_mode=false\n", encoding="utf-8")

    # Part A: Gateway emojis in settings_ready MUST populate cache with ZERO REST requests
    gw_bot = SimpleNamespace(
        s=None,
        gateway=SimpleNamespace(
            session=SimpleNamespace(
                settings_ready={
                    "guilds": {
                        "900": {
                            "id": "900",
                            "name": "GW Emoji Server",
                            "emojis": {"301": {"id": "301", "name": "gw_fire", "animated": True}},
                        }
                    }
                }
            )
        ),
    )
    utils.register_discord_client(tok, gw_bot)
    import requests as _req
    monkeypatch.setattr(_req, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("REST called even though Gateway had emojis!")))
    try:
        cache_gw = emoji_commands._build_full_cache(tok, force_refresh=True)
        assert cache_gw["900"][0]["name"] == "gw_fire"
    finally:
        utils.unregister_discord_client(tok, gw_bot)
        emoji_commands.EMOJI_CACHE.clear()

    # Part B: When REST fallback is used across many guilds and 401 happens on guild #1, loop must abort immediately
    calls = []

    def _fake_get(url, headers=None, timeout=None, **kwargs):
        calls.append(url)
        if url.endswith("/users/@me/guilds"):
            return SimpleNamespace(
                status_code=200,
                headers={},
                json=lambda: [{"id": str(i), "name": f"G{i}"} for i in range(1, 20)],
            )
        if "/emojis" in url:
            return SimpleNamespace(status_code=401, headers={}, text='{"message":"Unauthorized"}', json=lambda: {"message": "Unauthorized"})
        return SimpleNamespace(status_code=401, headers={}, text='{"message":"Unauthorized"}', json=lambda: {"message": "Unauthorized"})

    monkeypatch.setattr(_req, "get", _fake_get)
    try:
        em_res = emoji_commands._build_full_cache(tok, force_refresh=True)
        assert em_res == {}
        # 1 call for /users/@me/guilds + ONLY 1 call for guild #1 emojis before 401 abort (not 19!)
        assert len(calls) == 2

        # Part C: handle_srvbackup aborts invite scraping on 401 and routes through discord_http_request
        utils.clear_discord_rest_state(tok)
        mgr = cog_manager.CogManager(cogs_dir="cogs")
        mgr._bootstrapped = True
        ok, _ = mgr.load_cog("c-chat-utils")
        assert ok
        chat_cog = sys.modules["stormgod_cog_c-chat-utils"]
        monkeypatch.setattr(chat_cog, "EXPORTS_DIR", str(tmp_path / "exports"))
        invite_hits = []
        utils.register_discord_client(
            tok,
            SimpleNamespace(
                s=None,
                gateway=SimpleNamespace(
                    session=SimpleNamespace(
                        settings_ready={
                            "guilds": {str(i): {"id": str(i), "name": f"Srv{i}"} for i in range(1, 10)}
                        }
                    )
                ),
            ),
        )

        def _fake_get_inv(url, headers=None, params=None, timeout=None, **kwargs):
            invite_hits.append(url)
            return SimpleNamespace(status_code=401, text='{"message":"Unauthorized"}', headers={"Content-Type": "application/json"}, json=lambda: {"message": "Unauthorized"})

        monkeypatch.setattr(_req, "get", _fake_get_inv)
        chat_cog.handle_srvbackup(SimpleNamespace(args=["srvbackup"], token=tok, bot=None))
        assert len(invite_hits) == 1
    finally:
        utils.unregister_discord_client(tok)
        utils.clear_discord_rest_state(tok)
        emoji_commands.EMOJI_CACHE.clear()


def test_gateway_reconnect_backoff_exponential_jitter_and_reset():
    # Healthy session resets failure counter and returns near-base delay (4s..6s)
    d_reset = main.compute_reconnect_delay(failures=5, uptime_sec=60.0, jitter_frac=0.0)
    assert d_reset == 5.0

    # Consecutive rapid failures ramp exponentially and cap cleanly at 60s
    d0 = main.compute_reconnect_delay(failures=0, uptime_sec=2.0, jitter_frac=0.0)
    d1 = main.compute_reconnect_delay(failures=1, uptime_sec=2.0, jitter_frac=0.0)
    d2 = main.compute_reconnect_delay(failures=2, uptime_sec=2.0, jitter_frac=0.0)
    d5 = main.compute_reconnect_delay(failures=5, uptime_sec=2.0, jitter_frac=0.0)
    assert d0 == 5.0 and d1 == 10.0 and d2 == 20.0 and d5 == 60.0

    # Jitter stays strictly within +-20% bounds and >= 1.0s
    samples = [main.compute_reconnect_delay(failures=2, uptime_sec=2.0, jitter_frac=0.2) for _ in range(25)]
    assert all(16.0 <= s <= 24.0 for s in samples)


def test_web_server_user_profile_uses_session_http_and_circuit_breaker(tmp_path, monkeypatch):
    from requests.structures import CaseInsensitiveDict

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=up.safe.tok\nsafe_rest_mode=true\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")
    web_server._invalidate_discord_cache()
    utils.clear_discord_rest_state("up.safe.tok")

    session_calls = []

    class _Sess:
        def __init__(self):
            self.headers = CaseInsensitiveDict({"User-Agent": utils.DISCORD_USER_AGENT, "X-Fingerprint": "fp.up.1"})

        def request(self, method, url, headers=None, params=None, json=None, timeout=None, **kwargs):
            session_calls.append((method, url, dict(headers or {})))
            return SimpleNamespace(
                status_code=401,
                headers={"Content-Type": "application/json"},
                text='{"message":"401: Unauthorized"}',
                json=lambda: {"message": "401: Unauthorized"},
            )

    bot = SimpleNamespace(s=_Sess(), gateway=SimpleNamespace(session=SimpleNamespace(settings_ready={})))
    utils.register_discord_client("up.safe.tok", bot)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # First call routes /users/{id}/profile and fallback /users/{id} through bot.s with X-Fingerprint -> sees 401 -> opens circuit
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/user_profile?id=123456789012345678", timeout=5)
        except urllib.error.HTTPError as err:
            assert err.code == 401

        assert len(session_calls) >= 1
        assert all(c[2].get("X-Fingerprint") == "fp.up.1" for c in session_calls)
        before_cnt = len(session_calls)

        # Second call to another user ID MUST be blocked immediately by the 401 circuit breaker with zero new REST calls
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/user_profile?id=223456789012345678", timeout=5)
        except urllib.error.HTTPError as err:
            body = json.loads(err.read().decode("utf-8"))
            assert err.code == 401 and "paused" in body.get("error", "").lower()

        assert len(session_calls) == before_cnt
    finally:
        utils.unregister_discord_client("up.safe.tok", bot)
        utils.clear_discord_rest_state("up.safe.tok")
        web_server._invalidate_discord_cache()
        server.shutdown()
        server.server_close()


def test_frontend_timeout_and_inflight_guards():
    with open("common/common.js", "r", encoding="utf-8") as f:
        common_js = f.read()
    with open("pages/index.html", "r", encoding="utf-8") as f:
        index_html = f.read()

    assert "function fetchWithTimeout(" in common_js
    assert "AbortController" in common_js
    assert "_pollInFlight" in common_js
    # No raw non-ASCII wheel arrow on home refresh button
    assert "\u21bb" not in index_html


def test_discord_me_cache_only_and_ws_backoff(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=me.cache.tok\nsafe_rest_mode=true\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")
    web_server._invalidate_discord_cache()
    utils.clear_discord_rest_state("me.cache.tok")

    rest_hits = []
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **kw: rest_hits.append(a[0]) or SimpleNamespace(status_code=500, text="unexpected", json=lambda: {}))

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # 1. With no Gateway user and no cache yet, ?cache_only=1 must make ZERO REST requests
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/me?cache_only=1", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert len(rest_hits) == 0
        assert data.get("pending") is True
        assert data.get("safe_mode") is True

        # 2. If Gateway user was saved to snapshot earlier, ?cache_only=1 serves it after memory clear with 0 REST requests
        web_server._save_snapshot_bucket("me.cache.tok", user={"id": "555", "username": "snapuser", "source": "gateway"})
        web_server._invalidate_discord_cache()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/me?cache_only=1", timeout=5) as resp2:
            snap_data = json.loads(resp2.read().decode("utf-8"))
        assert len(rest_hits) == 0
        assert snap_data.get("id") == "555"
        assert snap_data.get("username") == "snapuser"

        with open("common/common.js", "r", encoding="utf-8") as f:
            common_js = f.read()
        assert "cache_only=1" in common_js
        assert "_wsReconnectFailures" in common_js
    finally:
        utils.clear_discord_rest_state("me.cache.tok")
        web_server._invalidate_discord_cache()
        server.shutdown()
        server.server_close()
