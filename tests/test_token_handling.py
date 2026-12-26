import json
import threading
import time
import urllib.parse
import urllib.request
from http.server import HTTPServer
from types import SimpleNamespace

import main
import spawner
import supabase_db
import utils
import web_server


def test_normalize_token_strips_quotes_whitespace_newlines_and_auth_label():
    raw = '  "Authorization: aaa.\nbbb.\r\nccc"\n'
    assert utils.normalize_token(raw) == "aaa.bbb.ccc"
    assert utils.normalize_token("'xxx.yyy.zzz'") == "xxx.yyy.zzz"
    assert utils.normalize_token("  user.token.here  ") == "user.token.here"


def test_read_config_prefers_config_txt_token_over_env_fallback(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text('token="cfg.user.token"\nprefix=.\n', encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "env.fallback.token")

    cfg = utils.read_config()
    assert cfg["token"] == "cfg.user.token"


def test_read_config_falls_back_to_env_when_config_txt_token_blank(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=\nprefix=.\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: '"env.user.token"')

    cfg = utils.read_config()
    assert cfg["token"] == "env.user.token"


def test_read_config_falls_back_to_env_even_if_supabase_raises(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "env.fallback.token")

    cfg = utils.read_config()
    assert cfg["token"] == "env.fallback.token"


def test_write_config_preserves_existing_keys_under_concurrent_delta_writes(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=initial.tok\nprefix=.\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    errors = []

    def writer(k, v):
        try:
            for i in range(15):
                utils.write_config({k: f"{v}_{i}"})
        except Exception as e:
            errors.append(e)

    t1 = threading.Thread(target=writer, args=("spam_sent_count", "cnt"))
    t2 = threading.Thread(target=writer, args=("token2", "tok2"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors
    final = utils.read_config()
    assert final["token"] == "initial.tok"
    assert final["prefix"] == "."
    assert final["spam_sent_count"] == "cnt_14"
    assert final["token2"] == "tok2_14"


def test_write_config_rejects_newline_injection_and_preserves_file_on_read_error(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=keep.me\nprefix=.\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    # Newlines in token or regular config values must not create extra config lines
    utils.write_config({"afk_msg": "hello\ninjected_key=bad"})
    cfg = utils.read_config()
    assert "injected_key" not in cfg
    assert cfg["token"] == "keep.me"

    # If reading existing config.txt fails, write_config must not wipe config.txt
    real_open = open

    def broken_read(path, mode="r", *args, **kwargs):
        if str(path) == str(cfg_path) and "r" in mode:
            raise OSError("locked")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", broken_read)
    try:
        try:
            utils.write_config({"prefix": "!"})
            assert False, "expected OSError"
        except OSError:
            pass
    finally:
        monkeypatch.setattr("builtins.open", real_open)

    assert "token=keep.me" in cfg_path.read_text(encoding="utf-8")


def test_discord_me_enriches_pfp_bio_and_status_and_reports_discord_reason(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=YOUR_TOKEN_HERE\ntoken2=backup.user.token\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    seen_calls = []

    def fake_get(url, headers=None, timeout=None, **kwargs):
        seen_calls.append((url, dict(headers or {})))
        auth = (headers or {}).get("Authorization", "")
        if auth in ("valid.user.token", "backup.user.token"):
            if url.endswith("/users/@me"):
                return SimpleNamespace(
                    status_code=200,
                    text=json.dumps({
                        "id": "123456789012345678",
                        "username": "alice",
                        "global_name": "Alice",
                        "avatar": "a_abc123",
                        "bio": "Storm God operator",
                        "accent_color": 13369344,
                    }),
                    json=lambda: {
                        "id": "123456789012345678",
                        "username": "alice",
                        "global_name": "Alice",
                        "avatar": "a_abc123",
                        "bio": "Storm God operator",
                        "accent_color": 13369344,
                    },
                )
            if url.endswith("/users/@me/settings"):
                return SimpleNamespace(
                    status_code=200,
                    text=json.dumps({
                        "status": "dnd",
                        "custom_status": {"text": "Grinding", "emoji_name": "⚡"},
                    }),
                    json=lambda: {
                        "status": "dnd",
                        "custom_status": {"text": "Grinding", "emoji_name": "⚡"},
                    },
                )
        return SimpleNamespace(
            status_code=401,
            text=json.dumps({"message": "401: Unauthorized", "code": 0}),
            json=lambda: {"message": "401: Unauthorized", "code": 0},
        )

    import requests
    monkeypatch.setattr(requests, "get", fake_get)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Quoted token must be stripped to raw user token and enriched with bio + status
        q = urllib.parse.quote('"valid.user.token"')
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/me?token={q}", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["id"] == "123456789012345678"
        assert data["bio"] == "Storm God operator"
        assert data["presence_status"] == "dnd"
        assert data["custom_status"]["text"] == "Grinding"
        assert seen_calls[0][1]["Authorization"] == "valid.user.token"

        # 2. Explicitly blank ?token= or whitespace-only ?token=%20 must NOT fall back
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/me?token=%20", timeout=5) as resp:
            blank_data = json.loads(resp.read().decode("utf-8"))
        assert blank_data == {"error": "No token provided"}

        # 3. Omitted ?token should skip YOUR_TOKEN_HERE and fall back to token2
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/me", timeout=5) as resp:
            fallback_data = json.loads(resp.read().decode("utf-8"))
        assert fallback_data["username"] == "alice"

        # 4. 401 should surface Discord's message
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/me?token=bad.tok", timeout=5) as resp:
            err_data = json.loads(resp.read().decode("utf-8"))
        assert "401" in err_data["error"]
        assert "Unauthorized" in err_data["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_post_discord_profile_updates_status_custom_status_and_bio(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=user.tok.one\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    patches = []
    gateway_updates = []
    web_server.set_presence_update_callback(lambda tok, status, custom_text, emoji: gateway_updates.append((tok, status, custom_text, emoji)))

    def fake_patch(url, headers=None, json=None, timeout=None, **kwargs):
        patches.append((url, dict(headers or {}), dict(json or {})))
        return SimpleNamespace(
            status_code=200,
            text='{"ok": true}',
            json=lambda: {"status": (json or {}).get("status", "idle"), "bio": (json or {}).get("bio", "New bio"), "custom_status": (json or {}).get("custom_status")},
        )

    import requests
    monkeypatch.setattr(requests, "patch", fake_patch)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/discord/profile",
            data=json.dumps({
                "slot": 1,
                "status": "idle",
                "custom_status": "Coding StormGod",
                "bio": "Updated bio here",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            res = json.loads(resp.read().decode("utf-8"))

        assert res["ok"] is True
        assert any(url.endswith("/users/@me/settings") and h["Authorization"] == "user.tok.one" and body["status"] == "idle" and body["custom_status"] == {"text": "Coding StormGod"} for url, h, body in patches)
        assert any(url.endswith("/users/@me/profile") and h["Authorization"] == "user.tok.one" and body == {"bio": "Updated bio here"} for url, h, body in patches)
        assert gateway_updates == [("user.tok.one", "idle", "Coding StormGod", "")]
    finally:
        web_server.set_presence_update_callback(None)
        server.shutdown()
        server.server_close()


def test_post_config_normalizes_tokens_and_preserves_env_fallback(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("prefix=.\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "env.fallback.token")

    notified = []
    web_server.set_config_change_callback(lambda cfg: notified.append(dict(cfg)))

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # Unrelated delta save must NOT materialize .env fallback into config.txt
        req0 = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/config",
            data=json.dumps({"prefix": "!"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req0, timeout=5) as resp0:
            json.loads(resp0.read().decode("utf-8"))
        assert "env.fallback.token" not in cfg_path.read_text(encoding="utf-8")

        # Token save normalizes quotes and notifies listener
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/config",
            data=json.dumps({"token": '  "raw.user.tok"  ', "token_status": "enabled"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        assert res["status"] == "success"
        assert res["config"]["token"] == "raw.user.tok"
        assert utils.read_config()["token"] == "raw.user.tok"
        assert notified[-1]["token"] == "raw.user.tok"
    finally:
        web_server.set_config_change_callback(None)
        server.shutdown()
        server.server_close()


def test_desired_tokens_from_config_handles_slots_and_avoids_collisions():
    cfg = {
        "token": '"tok.one"',
        "token_status": "enabled",
        "token1": "tok.colliding",
        "token_status1": "enabled",
        "token2": "tok.two",
        "token_status2": "disabled",
        "token3": "tok.three",
        "token_status3": "enabled",
        "token_backup": "tok.backup",
        "token_status_backup": "enabled",
        "token4": "YOUR_TOKEN_HERE",
        "token_status4": "enabled",
    }
    slots = main.desired_tokens_from_config(cfg)
    assert slots[1] == "tok.one"
    assert slots[3] == "tok.three"
    assert set(slots.values()) == {"tok.one", "tok.colliding", "tok.three", "tok.backup"}
    assert len(slots) == 4


def test_token_runtime_manager_sets_stop_event_on_4004_and_reloads_cleanly():
    events = []
    stop_events = {}
    stopped_ev_on_4004 = threading.Event()
    good_started = threading.Event()
    good_stopped = threading.Event()
    mgr_ref = [None]

    class FakeGateway:
        def __init__(self, tok, stop_ev):
            self.tok = tok
            self.stop_ev = stop_ev
            self._last_close_event = None
            self.closed = False

        def close(self):
            self.closed = True
            self.stop_ev.set()

    def runner(tok, slot_id, stop_ev):
        events.append(("start", slot_id, tok))
        gw = FakeGateway(tok, stop_ev)
        stop_events[(slot_id, tok)] = (gw, stop_ev)
        if mgr_ref[0] is not None:
            mgr_ref[0].set_gateway(slot_id, tok, gw)
        if tok == "bad.token":
            gw._last_close_event = {"code": 4004, "reason": "Authentication failed."}
            stop_ev.set()
            stopped_ev_on_4004.set()
            return gw, True
        good_started.set()
        stop_ev.wait(timeout=2.0)
        events.append(("stop", slot_id, tok))
        good_stopped.set()
        return gw, False

    mgr = main.TokenRuntimeManager(runner=runner)
    mgr_ref[0] = mgr
    mgr.reconcile({"token": "bad.token", "token_status": "enabled"})
    assert stopped_ev_on_4004.wait(timeout=1.0)
    assert stop_events[(1, "bad.token")][1].is_set()
    assert events.count(("start", 1, "bad.token")) == 1

    mgr.reconcile({"token": "good.token", "token_status": "enabled"})
    assert good_started.wait(timeout=1.0)

    mgr.reconcile({"token": "good.token", "token_status": "disabled"})
    assert good_stopped.wait(timeout=1.0)
    assert stop_events[(1, "good.token")][0].closed is True
    mgr.stop_all()


def test_spawner_exits_promptly_when_stop_event_set(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("spam_enabled=false\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(spawner, "read_config", utils.read_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    stop_ev = threading.Event()
    done_ev = threading.Event()

    def run():
        spawner.run_spammer(bot=None, token="tok", stop_event=stop_ev)
        done_ev.set()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    stop_ev.set()
    assert done_ev.wait(timeout=1.5)


def test_discord_profile_validation_and_error_paths(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=user.tok.one\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    patches = []

    def fake_patch(url, headers=None, json=None, timeout=None, **kwargs):
        patches.append((url, dict(json or {})))
        return SimpleNamespace(status_code=200, text="{}", json=lambda: {"status": "online", "custom_status": None})

    import requests
    monkeypatch.setattr(requests, "patch", fake_patch)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # Invalid status -> HTTP 400
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/discord/profile",
            data=json.dumps({"slot": 1, "status": "bogus"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(bad_req, timeout=5)
            assert False, "expected HTTP 400"
        except urllib.error.HTTPError as e:
            assert e.code == 400
            err_body = json.loads(e.read().decode("utf-8"))
            assert err_body["ok"] is False

        # Clearing custom_status sends None
        clr_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/discord/profile",
            data=json.dumps({"slot": 1, "custom_status": ""}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(clr_req, timeout=5) as resp:
            ok_body = json.loads(resp.read().decode("utf-8"))
        assert ok_body["ok"] is True
        assert patches[-1][1] == {"custom_status": None}
    finally:
        server.shutdown()
        server.server_close()


def test_discord_guilds_channels_user_and_non_json_error(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=YOUR_TOKEN_HERE\ntoken2=backup.user.tok\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    seen = []

    def fake_get(url, headers=None, timeout=None, **kwargs):
        seen.append((url, (headers or {}).get("Authorization")))
        if "guilds/999/channels" in url:
            return SimpleNamespace(status_code=503, text="Upstream Gateway Timeout", json=lambda: (_ for _ in ()).throw(ValueError("not json")))
        if url.endswith("/users/@me/guilds"):
            return SimpleNamespace(status_code=200, text='[{"id":"1","name":"Srv"}]', json=lambda: [{"id": "1", "name": "Srv"}])
        return SimpleNamespace(status_code=200, text='{"id":"42","username":"bob"}', json=lambda: {"id": "42", "username": "bob"})

    import requests
    monkeypatch.setattr(requests, "get", fake_get)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/guilds", timeout=5) as resp:
            guilds = json.loads(resp.read().decode("utf-8"))
        assert guilds == [{"id": "1", "name": "Srv"}]
        assert seen[-1][1] == "backup.user.tok"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/channels?guild_id=999", timeout=5) as resp:
            ch_err = json.loads(resp.read().decode("utf-8"))
        assert "503" in ch_err["error"]
        assert "Upstream Gateway Timeout" in ch_err["error"]

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/user?id=42", timeout=5) as resp:
            usr = json.loads(resp.read().decode("utf-8"))
        assert usr["username"] == "bob"
    finally:
        server.shutdown()
        server.server_close()


def test_write_config_invalidates_supabase_cache_when_remote_sync_fails(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=old.tok\n", encoding="utf-8")

    invalidated = []
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: True)
    monkeypatch.setattr(supabase_db, "set_many_config", lambda updates: False)
    monkeypatch.setattr(supabase_db, "invalidate_cache", lambda: invalidated.append(True))
    monkeypatch.setattr(supabase_db, "get_all_config", lambda: {})
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    utils.write_config({"token": "new.tok"})
    assert invalidated == [True]
    assert utils.read_config()["token"] == "new.tok"


def test_post_discord_profile_preserves_custom_status_and_falls_back_bio(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=user.tok.one\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    gateway_updates = []
    web_server.set_presence_update_callback(lambda tok, status, custom_text, emoji: gateway_updates.append((tok, status, custom_text, emoji)))

    bio_urls = []

    def fake_patch(url, headers=None, json=None, timeout=None, **kwargs):
        if url.endswith("/users/@me/settings"):
            return SimpleNamespace(
                status_code=200,
                text="{}",
                json=lambda: {"status": "dnd", "custom_status": {"text": "Existing", "emoji_name": "🔥"}},
            )
        bio_urls.append(url)
        if url.endswith("/users/@me/profile"):
            return SimpleNamespace(status_code=404, text="Not Found", json=lambda: {"message": "404: Not Found"})
        return SimpleNamespace(status_code=200, text="{}", json=lambda: {"bio": "Fallback bio"})

    import requests
    monkeypatch.setattr(requests, "patch", fake_patch)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # Status-only change must NOT wipe existing custom_status in OP 3 gateway callback
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/discord/profile",
            data=json.dumps({"slot": 1, "status": "dnd"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        assert res["ok"] is True
        assert gateway_updates == [("user.tok.one", "dnd", "Existing", "🔥")]

        # Bio update tries /users/@me/profile and falls back to /users/@me on 404
        req_bio = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/discord/profile",
            data=json.dumps({"slot": 1, "bio": "Fallback bio"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_bio, timeout=5) as resp_bio:
            res_bio = json.loads(resp_bio.read().decode("utf-8"))
        assert res_bio["ok"] is True
        assert res_bio["bio"] == "Fallback bio"
        assert bio_urls == ["https://discord.com/api/v9/users/@me/profile", "https://discord.com/api/v9/users/@me"]
    finally:
        web_server.set_presence_update_callback(None)
        server.shutdown()
        server.server_close()


def test_token_runtime_manager_done_flag_prevents_race_and_applies_backoff():
    starts = []
    allow_finish = threading.Event()
    started = threading.Event()

    def runner(tok, slot_id, stop_ev):
        starts.append(tok)
        started.set()
        stop_ev.set()
        allow_finish.wait(timeout=1.5)
        return None, True  # auth_failed=True

    mgr = main.TokenRuntimeManager(runner=runner)
    mgr.reconcile({"token": "race.tok", "token_status": "enabled"})
    assert started.wait(timeout=1.0)
    # While stop_ev is already set inside runner BEFORE runner returns, reconcile must NOT launch duplicate
    mgr.reconcile({"token": "race.tok", "token_status": "enabled"})
    assert starts == ["race.tok"]
    allow_finish.set()

    # Non-auth exception applies backoff before retry
    crash_count = []
    crash_done = threading.Event()

    def crashing_runner(tok, slot_id, stop_ev):
        crash_count.append(tok)
        crash_done.set()
        raise RuntimeError("transient init failure")

    mgr2 = main.TokenRuntimeManager(runner=crashing_runner)
    mgr2.reconcile({"token": "crash.tok", "token_status": "enabled"})
    assert crash_done.wait(timeout=1.0)
    mgr2._slots[1]["thread"].join(timeout=1.0)
    # After _worker finishes (done=True), reconcile must respect retry_after backoff and NOT re-launch
    mgr2.reconcile({"token": "crash.tok", "token_status": "enabled"})
    assert len(crash_count) == 1
    mgr.stop_all()
    mgr2.stop_all()


def test_suser_uses_user_token_members_search_and_relationships_with_avatars(tmp_path, monkeypatch):
    from cogs import suser as suser_cog

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=user.tok.search\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    def fake_get(url, headers=None, params=None, timeout=None, **kwargs):
        if url.endswith("/users/@me/guilds"):
            return SimpleNamespace(status_code=200, text="[]", json=lambda: [{"id": "100", "name": "Alpha Guild"}, {"id": "200", "name": "Beta Guild"}])
        if url.endswith("/users/@me/relationships"):
            return SimpleNamespace(
                status_code=200,
                text="[]",
                json=lambda: [{"id": "555", "type": 1, "nickname": "ryu_bro", "user": {"id": "555", "username": "friend_one", "global_name": "Ryu Friend", "avatar": "av555", "discriminator": "0"}}],
            )
        if url.endswith("/users/@me/channels"):
            return SimpleNamespace(status_code=200, text="[]", json=lambda: [])
        if "/members/search" in url:
            return SimpleNamespace(status_code=403, text='{"message":"Missing Access"}', json=lambda: {"message": "Missing Access"})
        return SimpleNamespace(status_code=404, text="{}", json=lambda: {})

    def fake_post(url, headers=None, json=None, timeout=None, **kwargs):
        if "guilds/100/members-search" in url:
            return SimpleNamespace(
                status_code=200,
                text="{}",
                json=lambda: {
                    "members": [
                        {"member": {"nick": "Dragon Ryu", "user": {"id": "777", "username": "ryu", "global_name": "Ryuuzaki", "avatar": "a_777", "discriminator": "0"}}}
                    ]
                },
            )
        return SimpleNamespace(status_code=403, text='{"message":"Forbidden"}', json=lambda: {"message": "Forbidden"})

    import requests
    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(suser_cog, "_fetch_guilds", suser_cog._fetch_guilds)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/suser?scope=all&q=ryu", timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["ok"] is True
        ids = [u["id"] for u in data["results"]]
        assert "777" in ids
        assert "555" in ids
        ryu_entry = next(u for u in data["results"] if u["id"] == "777")
        assert ryu_entry["avatar_url"].endswith("/avatars/777/a_777.gif?size=128")
        assert ryu_entry["servers"][0]["name"] == "Alpha Guild"
        assert ryu_entry["servers"][0]["nick"] == "Dragon Ryu"
    finally:
        server.shutdown()
        server.server_close()


def test_user_profile_endpoint_returns_full_profile(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=user.tok.profile\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    def fake_get(url, headers=None, params=None, timeout=None, **kwargs):
        if "/users/777/profile" in url:
            return SimpleNamespace(
                status_code=200,
                text="{}",
                json=lambda: {
                    "user": {"id": "777", "username": "ryu", "global_name": "Ryuuzaki", "avatar": "a_777", "banner": "bn777", "accent_color": 16711680, "discriminator": "0"},
                    "user_profile": {"bio": "Shadow master", "pronouns": "he/him", "banner": "bn777", "accent_color": 16711680},
                    "mutual_guilds": [{"id": "100", "nick": "Dragon Ryu"}],
                    "connected_accounts": [{"type": "github", "name": "ryu-dev", "verified": True}],
                },
            )
        if url.endswith("/users/@me/guilds"):
            return SimpleNamespace(status_code=200, text="[]", json=lambda: [{"id": "100", "name": "Alpha Guild"}])
        return SimpleNamespace(status_code=404, text="{}", json=lambda: {})

    import requests
    monkeypatch.setattr(requests, "get", fake_get)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/discord/user_profile?id=777", timeout=8) as resp:
            prof = json.loads(resp.read().decode("utf-8"))
        assert prof["ok"] is True
        assert prof["id"] == "777"
        assert prof["bio"] == "Shadow master"
        assert prof["pronouns"] == "he/him"
        assert prof["avatar_url"].endswith("/avatars/777/a_777.gif?size=128")
        assert prof["banner_url"].endswith("/banners/777/bn777.png?size=600")
        assert prof["mutual_guilds"][0]["name"] == "Alpha Guild"
        assert prof["connected_accounts"][0]["name"] == "ryu-dev"
    finally:
        server.shutdown()
        server.server_close()


def test_suser_avoids_bot_endpoint_aborts_on_401_and_throttles_gateway_op8(monkeypatch):
    from cogs import suser as suser_cog

    suser_cog.clear_search_caches()
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None, **kwargs):
        calls.append(("GET", url))
        return SimpleNamespace(status_code=403, text='{"message":"Missing Access"}', json=lambda: {"message": "Missing Access"})

    def fake_post(url, headers=None, json=None, timeout=None, **kwargs):
        calls.append(("POST", url))
        if "guilds/100/members-search" in url:
            return SimpleNamespace(status_code=403, text='{"message":"Missing Access"}', json=lambda: {"message": "Missing Access"})
        if "guilds/200/members-search" in url:
            return SimpleNamespace(status_code=401, text='{"message":"Unauthorized"}', json=lambda: {"message": "Unauthorized"})
        return SimpleNamespace(status_code=200, text="{}", json=lambda: {"members": []})

    import requests
    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(suser_cog, "GUILD_PACE_RANGE", (0.0, 0.0))

    raw_hits, scanned, errors, aborted_reason = suser_cog.scan_guilds_gently(
        "tok.safe.1",
        [{"id": "100", "name": "One"}, {"id": "200", "name": "Two"}, {"id": "300", "name": "Three"}],
        "ryu",
    )
    assert aborted_reason != ""
    assert not any("/members/search" in url for _, url in calls)
    assert not any("guilds/300/members-search" in url for _, url in calls)

    # Also verify TokenRuntimeManager never bursts OP 8 across multiple guilds
    op8_calls = []

    class _FakeReq:
        def searchGuildMembers(self, gid, **kwargs):
            op8_calls.append(gid)

    class _FakeGateway:
        connected = True
        request = _FakeReq()
        session = SimpleNamespace(guilds={
            "100": {"name": "One", "members": {}},
            "200": {"name": "Two", "members": {}},
            "300": {"name": "Three", "members": {}},
        })

    mgr = main.TokenRuntimeManager(runner=lambda *a: (None, False))
    mgr._slots[1] = {
        "token": "tok.safe.1",
        "stop_event": threading.Event(),
        "gateway": _FakeGateway(),
        "auth_failed": False,
        "done": False,
        "failures": 0,
        "retry_after": 0.0,
    }
    mgr.search_guild_members("tok.safe.1", ["100", "200", "300"], "ryu")
    assert op8_calls == []


def test_suser_background_job_queues_supersedes_and_caches_profile_calls(tmp_path, monkeypatch):
    from cogs import suser as suser_cog

    suser_cog.clear_search_caches()
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=user.bg.tok\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")
    monkeypatch.setattr(suser_cog, "GUILD_PACE_RANGE", (0.12, 0.14))

    get_counts = {"guilds": 0, "rel": 0, "dms": 0}
    post_guilds = []

    def fake_get(url, headers=None, params=None, timeout=None, **kwargs):
        if url.endswith("/users/@me/guilds"):
            get_counts["guilds"] += 1
            return SimpleNamespace(
                status_code=200,
                text="[]",
                json=lambda: [{"id": str(i), "name": f"Guild {i}"} for i in range(100, 106)],
            )
        if url.endswith("/users/@me/relationships"):
            get_counts["rel"] += 1
            return SimpleNamespace(
                status_code=200,
                text="[]",
                json=lambda: [{"id": "555", "type": 1, "nickname": "ryu_pal", "user": {"id": "555", "username": "ryu_friend", "global_name": "Ryu Friend", "avatar": "", "discriminator": "0"}}],
            )
        if url.endswith("/users/@me/channels"):
            get_counts["dms"] += 1
            return SimpleNamespace(status_code=200, text="[]", json=lambda: [])
        return SimpleNamespace(status_code=404, text="{}", json=lambda: {})

    def fake_post(url, headers=None, json=None, timeout=None, **kwargs):
        post_guilds.append(url)
        if "guilds/105/members-search" in url:
            return SimpleNamespace(
                status_code=200,
                text="{}",
                json=lambda: {"members": [{"member": {"nick": "Final Ryu", "user": {"id": "905", "username": "ryu_final", "global_name": "Ryu Final", "avatar": "", "discriminator": "0"}}}]},
            )
        return SimpleNamespace(status_code=200, text="{}", json=lambda: {"members": []})

    import requests
    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setattr(requests, "post", fake_post)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/suser?scope=all&q=ry&async=1", timeout=5) as resp1:
            d1 = json.loads(resp1.read().decode("utf-8"))
        assert d1["ok"] is True
        assert "job_id" in d1
        assert d1["pending"] is True

        # Supersede quickly with "ryu"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/suser?scope=all&q=ryu&async=1", timeout=5) as resp2:
            d2 = json.loads(resp2.read().decode("utf-8"))
        assert d2["ok"] is True
        job_id = d2["job_id"]

        # Wait for background job #2 to finish via /api/suser/status polling
        deadline = time.time() + 5.0
        final = d2
        while final.get("pending") and time.time() < deadline:
            time.sleep(0.1)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/suser/status?job_id={job_id}", timeout=5) as st_resp:
                final = json.loads(st_resp.read().decode("utf-8"))

        assert final["pending"] is False
        ids = [u["id"] for u in final["results"]]
        assert "905" in ids
        assert "555" in ids
        # Guilds, relationships, and DM lists were fetched once and reused across both searches
        assert get_counts["guilds"] == 1
        assert get_counts["rel"] == 1
        assert get_counts["dms"] == 1
    finally:
        server.shutdown()
        server.server_close()


def test_render_cloud_fallbacks_healthz_state_sse_and_env_tokens(tmp_path, monkeypatch):
    # No config.txt on disk (fresh cloud container) + DISCORD_TOKEN / DISCORD_TOKEN2 env vars
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setenv("DISCORD_TOKEN", '"primary.env.token"')
    monkeypatch.setenv("DISCORD_TOKEN2", "secondary.env.token")

    cfg = utils.read_config()
    assert cfg["token"] == "primary.env.token"
    assert cfg["token2"] == "secondary.env.token"

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as hz:
            assert hz.status == 200
            hbody = json.loads(hz.read().decode("utf-8"))
        assert hbody["status"] == "ok"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as st:
            assert st.status == 200
            sbody = json.loads(st.read().decode("utf-8"))
        assert sbody["config"]["token"] == "primary.env.token"
        assert "accounts" in sbody
        assert "media" in sbody
        assert "cmd_activity" in sbody

        # SSE stream fallback works over single HTTP port without separate 8086 WS
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events", timeout=5) as sse:
            assert sse.status == 200
            assert "text/event-stream" in (sse.headers.get("Content-Type") or "")
            first_chunk = b""
            for _ in range(10):
                line = sse.readline()
                first_chunk += line
                if line == b"\n":
                    break
            assert b"data:" in first_chunk
    finally:
        server.shutdown()
        server.server_close()


def test_docker_and_render_deployment_manifest_ready():
    from pathlib import Path
    repo_root = Path(__file__).resolve().parent.parent
    reqs = (repo_root / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "beautifulsoup4" in reqs
    for unused_heavy in ("onnxruntime", "imagehash", "numpy"):
        assert unused_heavy not in reqs

    dockerignore_path = repo_root / ".dockerignore"
    assert dockerignore_path.exists()
    di = dockerignore_path.read_text(encoding="utf-8")
    assert ".env" in di
    assert "config.txt" in di

    import re
    render_yaml = (repo_root / "render.yaml").read_text(encoding="utf-8")
    assert "healthCheckPath: /healthz" in render_yaml
    assert re.search(r'-\s*key:\s*USE_SUPABASE\s*\r?\n\s*value:\s*"?true"?', render_yaml)
    assert "SUPABASE_URL" in render_yaml
    assert "SUPABASE_SECRET_KEY" in render_yaml
    assert "plan: free" in render_yaml
    assert "autoDeployTrigger: commit" in render_yaml
    assert "sync: false" not in render_yaml

    pyproject = (repo_root / "pyproject.toml").read_text(encoding="utf-8").lower()
    for dep in ("python-dotenv", "pillow", "websockets", "yt-dlp", "beautifulsoup4", "discum", "requests"):
        assert dep in pyproject


def test_home_page_has_single_user_search_box():
    from pathlib import Path
    repo_root = Path(__file__).resolve().parent.parent
    home_html = (repo_root / "pages" / "index.html").read_text(encoding="utf-8")
    common_js = (repo_root / "common" / "common.js").read_text(encoding="utf-8")

    assert 'id="home-suser-section"' in home_html
    assert 'id="home-suser-query"' in home_html
    assert 'id="suser-modal"' not in home_html
    assert 'id="suser-query"' not in home_html
    assert 'id="open-suser-btn"' not in home_html
    assert "runGuiUserSearch" not in common_js
    assert "suser-modal" not in common_js


def test_web_server_head_healthz_cwd_independence_and_secret_guard(tmp_path, monkeypatch):
    from pathlib import Path
    repo_root = Path(__file__).resolve().parent.parent
    (tmp_path / "other_cwd").mkdir()
    monkeypatch.chdir(tmp_path / "other_cwd")

    # Create sensitive files inside a temp BASE_DIR alongside a dummy page
    site_dir = tmp_path / "site"
    (site_dir / "pages").mkdir(parents=True)
    (site_dir / "pages" / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    (site_dir / ".env").write_text("DISCORD_TOKEN=secret.tok\n", encoding="utf-8")
    (site_dir / "config.txt").write_text("token=secret.tok\n", encoding="utf-8")
    (site_dir / "main.py").write_text("print('secret')\n", encoding="utf-8")

    monkeypatch.setattr(web_server, "BASE_DIR", str(site_dir))
    monkeypatch.setattr(web_server, "INDEX_FILE", str(site_dir / "pages" / "index.html"))

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # HEAD /healthz and HEAD / must return 200 (Render health checks)
        for path in ("/healthz", "/"):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method="HEAD")
            with urllib.request.urlopen(req, timeout=5) as resp:
                assert resp.status == 200

        # Static page resolves relative to BASE_DIR even when cwd != BASE_DIR
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/pages/index.html", timeout=5) as resp:
            assert resp.status == 200
            assert b"<html>ok</html>" in resp.read()

        # Sensitive files must not be served publicly via static handler
        for secret_path in ("/.env", "/config.txt", "/main.py", "/pages/", "/data%5csecret.db", "/messages/spam.txt"):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}{secret_path}", timeout=5)
                assert False, f"Expected error for sensitive static path {secret_path}"
            except urllib.error.HTTPError as e:
                assert e.code in (403, 404)
    finally:
        server.shutdown()
        server.server_close()


def test_discum_types_patch_handles_forum_and_media_channels():
    from discum.gateway.start.parse import StartParse
    utils.patch_discum_types()
    fake_ready = {
        "d": {
            "session_id": "sess1",
            "user": {"id": "100", "username": "tester"},
            "users": [],
            "relationships": [{"id": "200", "type": 5}],
            "private_channels": [{"id": "300", "type": 15, "recipient_ids": []}],
            "user_settings": {},
            "merged_members": [[{"user_id": "100"}]],
            "guilds": [
                {
                    "id": "1466663697916231710",
                    "name": "DevSoc",
                    "emojis": [],
                    "roles": [],
                    "channels": [
                        {"id": "1", "type": 0, "name": "general"},
                        {"id": "2", "type": 15, "name": "forum"},
                        {"id": "3", "type": 16, "name": "media"},
                    ],
                }
            ],
        }
    }
    parsed = StartParse.ready(fake_ready)
    assert parsed["guilds"]["1466663697916231710"]["channels"]["2"]["type"] == "guild_forum"
    assert parsed["guilds"]["1466663697916231710"]["channels"]["3"]["type"] == "guild_media"


def test_suser_uses_gateway_op8_when_rest_returns_403_and_honors_202_retry_after(monkeypatch):
    from cogs import suser as suser_cog

    suser_cog.clear_search_caches()

    # 1. _api_post must honor retry_after=15 on HTTP 202 (not clamp to 10s)
    slept = []
    monkeypatch.setattr(suser_cog.time, "sleep", lambda s: slept.append(s))

    post_attempts = {"n": 0}

    def fake_post_202(url, headers=None, json=None, timeout=None, **kwargs):
        post_attempts["n"] += 1
        if post_attempts["n"] == 1:
            return SimpleNamespace(
                status_code=202,
                headers={},
                text='{"message":"Index not yet available","retry_after":15}',
                json=lambda: {"message": "Index not yet available", "retry_after": 15},
            )
        return SimpleNamespace(
            status_code=200,
            headers={},
            text='{"members":[]}',
            json=lambda: {"members": []},
        )

    import requests
    monkeypatch.setattr(requests, "post", fake_post_202)
    _, status_202, _ = suser_cog._api_post("https://discord.com/api/v9/guilds/100/members-search", "tok.202", {"and_query": {}}, retries=1)
    assert status_202 == 200
    assert slept and slept[0] >= 15.0

    # 2. Single-guild gateway search fires OP 8 even when self user is already cached in session.guilds
    op8_requests = []
    mgr_ref = [None]

    class _FakeReq2:
        def searchGuildMembers(self, gid, query="", limit=25, presences=False, user_ids=None, nonce=None):
            op8_requests.append((gid, query, nonce))
            # Simulate incoming GUILD_MEMBERS_CHUNK asynchronously
            if mgr_ref[0] is not None:
                mgr_ref[0].ingest_guild_members_chunk({
                    "guild_id": str(gid),
                    "nonce": nonce,
                    "chunk_index": 0,
                    "chunk_count": 1,
                    "members": [
                        {"user": {"id": "1319", "username": "viciouss__", "global_name": "VICIOUS", "avatar": None}, "nick": None}
                    ],
                })

    class _FakeGateway2:
        connected = True
        READY = True
        request = _FakeReq2()
        session = SimpleNamespace(
            settings_ready={
                "guilds": {
                    "1466": {
                        "name": "DevSoc",
                        "members": {"100": {"user": {"id": "100", "username": "selfuser"}}},
                    }
                }
            }
        )

    mgr = main.TokenRuntimeManager(runner=lambda *a: (None, False))
    mgr_ref[0] = mgr
    mgr._slots[1] = {
        "token": "tok.op8",
        "stop_event": threading.Event(),
        "gateway": _FakeGateway2(),
        "auth_failed": False,
        "done": False,
        "failures": 0,
        "retry_after": 0.0,
    }

    # Simulate REST 403 Missing Access on DevSoc -> scan_guilds_gently falls back to gateway_cb
    def fake_post_403(url, headers=None, json=None, timeout=None, **kwargs):
        return SimpleNamespace(status_code=403, headers={}, text='{"message":"Missing Access"}', json=lambda: {"message": "Missing Access"})

    monkeypatch.setattr(requests, "post", fake_post_403)
    monkeypatch.setattr(suser_cog, "GUILD_PACE_RANGE", (0.0, 0.0))

    hits, scanned, errors, abort_msg = suser_cog.scan_guilds_gently(
        "tok.op8",
        [{"id": "1466", "name": "DevSoc"}],
        "vicious",
        gateway_cb=mgr.search_guild_members,
    )
    assert len(op8_requests) == 1
    assert len(hits) == 1
    assert hits[0][2][0]["user"]["username"] == "viciouss__"


def test_render_redacts_tokens_and_supports_dashboard_password(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("DISCORD_TOKEN", "secret.render.token")
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
            body = resp.read().decode("utf-8")
        assert "secret.render.token" not in body
        snap = json.loads(body)
        assert snap["config"]["token_configured"] is True

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=5) as resp2:
            cfg_body = resp2.read().decode("utf-8")
        assert "secret.render.token" not in cfg_body

        # With DASHBOARD_PASSWORD set, /api/state requires Basic auth while /healthz stays open
        monkeypatch.setenv("DASHBOARD_PASSWORD", "opensesame")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as hz:
            assert hz.status == 200
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5)
            assert False, "expected HTTP 401 without Basic Auth"
        except urllib.error.HTTPError as e:
            assert e.code == 401
    finally:
        server.shutdown()
        server.server_close()


def test_discum_commands_read_and_reply_including_help_and_fallback_text(tmp_path, monkeypatch):
    import cog_manager
    import commands
    import image_renderer
    import utility_controller

    # 1. Verify image_renderer.generate_help_card no longer raises NameError('COMMANDS_DOC')
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=user.cmd.tok\nlistener_id=\nprefix=.\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(image_renderer, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(image_renderer, "FONTS_DIR", str(tmp_path / "fonts"))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    # Prevent external network font downloads during test
    monkeypatch.setattr(image_renderer, "_download_font", lambda *a, **k: None)

    card_path = image_renderer.generate_help_card("STORM GOD HELP CENTER", ["◈  CORE MODULES  [11 cmds]", "    .help | .ping | .status"], output_filename="help_test.png")
    assert card_path.endswith("help_test.png")

    # 2. Test utils.send_text_to_discord splits >1950 chars and falls back to REST when bot fails
    post_calls = []

    def fake_post(url, headers=None, files=None, data=None, json=None, timeout=None, **kwargs):
        post_calls.append({"url": url, "headers": headers or {}, "files": bool(files), "data": data, "json": json})
        return SimpleNamespace(status_code=200, text="{}")

    import requests
    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(requests, "get", lambda *a, **k: SimpleNamespace(status_code=404, text="{}"))

    class _FailingBot:
        class _Gateway:
            class _Session:
                user = {"id": "777888", "username": "tester"}
            session = _Session()
        gateway = _Gateway()

        def sendMessage(self, cid, text, **kwargs):
            return SimpleNamespace(status_code=400, text="Bad Request")

    assert hasattr(utils, "send_text_to_discord")
    long_text = "\n".join(f"Line {i}: " + ("x" * 90) for i in range(40))
    ok = utils.send_text_to_discord("user.cmd.tok", "555666", long_text, bot=_FailingBot())
    assert ok is True
    assert len(post_calls) >= 2
    assert all(len(c["json"]["content"]) <= 1950 for c in post_calls)
    assert all(c["headers"].get("Authorization") == "user.cmd.tok" for c in post_calls)

    # 3. Audit all Discord commands via utility_controller.on_message with empty listener_id=''
    #    and simulate discum KeyError on unknown message type >= 24
    cm = cog_manager.get_cog_manager()
    cm.bootstrap()

    img_calls = []
    txt_calls = []
    monkeypatch.setattr(
        utils,
        "send_image_to_discord",
        lambda tok, cid, fp, content="", components=None, auto_delete_delay=0: (
            img_calls.append({"tok": tok, "cid": cid, "components": components}),
            True,
        )[1],
    )
    monkeypatch.setattr(commands, "send_image_to_discord", utils.send_image_to_discord)
    monkeypatch.setattr(
        utils,
        "send_text_to_discord",
        lambda tok, cid, msg, bot=None: (txt_calls.append((cid, msg)), True)[1],
    )
    monkeypatch.setattr(commands, "send_text_to_discord", utils.send_text_to_discord, raising=False)

    class _OkBot:
        class _Gateway:
            class _Session:
                user = {"id": "777888", "username": "tester"}
            session = _Session()
        gateway = _Gateway()

        def sendMessage(self, cid, msg, **kwargs):
            txt_calls.append((cid, msg))
            return SimpleNamespace(status_code=200, text="{}")

    bot = _OkBot()

    class _EventResp:
        def __init__(self, d, broken_parse=False):
            self.raw = {"t": "MESSAGE_CREATE", "d": d}
            self._broken = broken_parse

            class _Ev:
                message = True
                message_deleted = False

            class _Parsed:
                def auto(_s):
                    if broken_parse:
                        raise KeyError(46)
                    return d

            self.event = _Ev()
            self.parsed = _Parsed()

    cmd_list = [
        ".help",
        ".help core",
        ".help music",
        ".help video",
        ".help utility",
        ".help cogs",
        ".ping",
        ".status",
        ".history",
        ".prefix",
        ".cid",
        ".uid",
        ".say hello world",
        ".dark",
        ".cooldown",
        ".stop",
        ".yes",
        ".no",
        ".premium",
        ".afk status",
        ".snipe",
        ".autoreply list",
        ".donate",
        ".c",
        ".elist",
        ".esearch wave",
        ".cog list",
        ".saved list",
        ".liked",
        ".extract",
        ".suser",
        ".mq show",
        ".vq show",
        ".mqueue",
        ".mstop",
        ".skip",
        ".allow",
        ".block",
        ".unknownxyz",
    ]
    for cmd_str in cmd_list:
        before = len(img_calls) + len(txt_calls)
        payload = {"id": "1001", "channel_id": "888", "guild_id": "777", "content": cmd_str, "author": {"id": "777888", "username": "tester"}}
        broken = cmd_str == ".ping"
        utility_controller.on_message(_EventResp(payload, broken_parse=broken), bot, "user.cmd.tok")
        after = len(img_calls) + len(txt_calls)
        assert after > before, f"Command did not send any reply: {cmd_str}"


def test_create_discum_client_uses_explicit_build_num(monkeypatch):
    import main
    import discum

    calls = []

    def fake_client(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(**kwargs)

    monkeypatch.setattr(discum, "Client", fake_client)
    monkeypatch.delenv("DISCORD_BUILD_NUM", raising=False)

    main.create_discum_client("sample.user.tok")
    assert len(calls) == 1
    assert calls[0]["token"] == "sample.user.tok"
    assert calls[0]["log"] is False
    assert isinstance(calls[0]["build_num"], int) and calls[0]["build_num"] > 0

    monkeypatch.setenv("DISCORD_BUILD_NUM", "412345")
    main.create_discum_client("sample.user.tok")
    assert calls[1]["build_num"] == 412345


def test_set_gateway_handles_slots_gateway_server():
    import main
    from discum.gateway.gateway import GatewayServer

    class _SlotsReq:
        __slots__ = ("_mgr", "sent")

        def __init__(self, mgr):
            self._mgr = mgr
            self.sent = []

        def searchGuildMembers(self, guild_id, query="", limit=25, presences=False, user_ids=None, nonce=None):
            self.sent.append((guild_id, query, nonce))

            def _deliver():
                time.sleep(0.05)
                self._mgr.ingest_guild_members_chunk({
                    "guild_id": str(guild_id),
                    "nonce": nonce,
                    "chunk_index": 0,
                    "chunk_count": 1,
                    "members": [{
                        "user": {"id": "1319003933816918026", "username": "viciouss__", "global_name": "VICIOUS"},
                        "nick": "",
                    }],
                })

            threading.Thread(target=_deliver, daemon=True).start()

    class _SlotsSession:
        __slots__ = ("settings_ready",)

        def __init__(self):
            self.settings_ready = {"guilds": {"1466663697916231710": {"name": "DevSoc", "members": {}}}}

    class _SlotsGateway:
        __slots__ = ("connected", "READY", "session", "request")

        def __init__(self, mgr):
            self.connected = True
            self.READY = True
            self.session = _SlotsSession()
            self.request = _SlotsReq(mgr)

        def close(self):
            pass

    # Verify discum GatewayServer still uses __slots__ (rejects dynamic attributes)
    assert "__slots__" in GatewayServer.__dict__

    mgr = main.TokenRuntimeManager(runner=lambda tok, sid, ev: (ev.wait(5.0), False))
    mgr.reconcile({"token": "tok.slots.one"})
    gw = _SlotsGateway(mgr)
    mgr.set_gateway(1, "tok.slots.one", gw, op8_listener=True)
    try:
        hits = mgr.search_guild_members("tok.slots.one", ["1466663697916231710"], "vicious")
        assert len(hits) == 1
        assert hits[0][0] == "1466663697916231710"
        assert any(m["user"]["username"] == "viciouss__" for m in hits[0][2])
    finally:
        mgr.stop_all()


def test_build_state_snapshot_exposes_active_ws_port(monkeypatch):
    import web_server

    monkeypatch.setattr(web_server, "read_config", lambda: {"token": "abc.def.ghi"})
    monkeypatch.setenv("RENDER", "true")

    monkeypatch.setattr(web_server, "_ACTIVE_WS_PORT", 0, raising=False)
    snap0 = web_server._build_state_snapshot()
    assert snap0["ws_port"] == 0
    assert snap0["config"]["token"] == ""
    assert snap0["config"]["token_configured"] is True

    monkeypatch.setattr(web_server, "_ACTIVE_WS_PORT", 8086, raising=False)
    snap1 = web_server._build_state_snapshot()
    assert snap1["ws_port"] == 8086


def test_security_and_suser_hardening_regression(tmp_path, monkeypatch):
    import asyncio
    import base64
    import socket
    import urllib.error
    import urllib.request
    import web_server
    import utils
    import utility_controller
    from cogs import suser as suser_cog

    # 1. is_token_key ignores synthetic *_configured metadata keys
    assert utils.is_token_key("token") is True
    assert utils.is_token_key("token2") is True
    assert utils.is_token_key("token_status") is False
    assert utils.is_token_key("token_configured") is False
    assert utils.is_token_key("token2_configured") is False

    normalized = web_server._normalize_config_updates({"token": '"abc"', "token_configured": True, "token2_configured": False})
    assert normalized == {"token": "abc"}

    # 2. safe_session_user & utility_controller survive Session.user KeyError before READY
    class _BrokenSession:
        settings_ready = {}

        @property
        def user(self):
            raise KeyError("user")

    broken_gw = SimpleNamespace(session=_BrokenSession())
    assert utils.safe_session_user(broken_gw) == {}

    class _PreReadyResp:
        raw = {"t": "MESSAGE_CREATE", "d": {"id": "1", "channel_id": "2", "content": "hi", "author": {"id": "9", "username": "u"}}}

        class _Ev:
            message = True
            message_deleted = False

        class _Parsed:
            def auto(_s):
                return {"id": "1", "channel_id": "2", "content": "hi", "author": {"id": "9", "username": "u"}}

        event = _Ev()
        parsed = _Parsed()

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("prefix=.\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    utility_controller.on_message(_PreReadyResp(), SimpleNamespace(gateway=broken_gw), "")

    # 3. _ws_handler enforces DASHBOARD_PASSWORD and redacts tokens on RENDER=true
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secretpw")
    monkeypatch.setattr(web_server, "read_config", lambda: {"token": "raw.secret.tok", "prefix": "."})

    class _FakeWS:
        def __init__(self, headers=None, incoming=()):
            self.request = SimpleNamespace(headers=headers or {})
            self._incoming = list(incoming)
            self.sent = []
            self.closed = None

        async def send(self, msg):
            self.sent.append(msg)

        async def close(self, code=1000, reason=""):
            self.closed = (code, reason)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._incoming:
                raise StopAsyncIteration
            return self._incoming.pop(0)

    unauth_ws = _FakeWS(headers={})
    asyncio.run(web_server._ws_handler(unauth_ws))
    assert unauth_ws.closed is not None and unauth_ws.closed[0] == 4001
    assert unauth_ws.sent == []

    auth_ws = _FakeWS(headers={"Authorization": "Bearer secretpw"})
    asyncio.run(web_server._ws_handler(auth_ws))
    assert auth_ws.closed is None
    assert auth_ws.sent, "Authorized WS client should receive initial state"
    assert "raw.secret.tok" not in "\n".join(auth_ws.sent)

    # 4. start_server(ws_port=0), Basic/Bearer auth HTTP 200, non-wildcard CORS, bounded POST, sync 202
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    web_server.start_server(http_port=port, ws_port=0, open_browser=False)
    assert web_server._ACTIVE_WS_PORT == 0

    b64 = base64.b64encode(b"user:secretpw").decode("ascii")
    req_ok = urllib.request.Request(f"http://127.0.0.1:{port}/api/state", headers={"Authorization": f"Basic {b64}"})
    with urllib.request.urlopen(req_ok, timeout=5) as r:
        assert r.status == 200
        assert r.headers.get("Access-Control-Allow-Origin") != "*"

    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.putrequest("POST", "/api/config")
    conn.putheader("Authorization", "Bearer secretpw")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", "99999999")
    conn.endheaders()
    resp_big = conn.getresponse()
    resp_big.read()
    conn.close()
    assert resp_big.status in (400, 413)

    req_arr = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/config",
        data=b"[1, 2, 3]",
        method="POST",
        headers={"Authorization": "Bearer secretpw", "Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(req_arr, timeout=5)
        assert False, "Expected HTTP 400 on non-dict JSON body"
    except urllib.error.HTTPError as e:
        assert e.code == 400

    # Sync single-guild 202 returns HTTP 202 instead of 502
    monkeypatch.setattr(suser_cog, "_fetch_guild_name", lambda tok, gid: "TestGuild")
    monkeypatch.setattr(suser_cog, "_search_guild_members", lambda tok, gid, q, limit=100, cancel_event=None: ([], 202, "indexing"))
    monkeypatch.setattr(web_server, "_GATEWAY_SEARCH_CALLBACK", None)
    req_202 = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/suser?scope=123456&q=alice",
        headers={"Authorization": "Bearer secretpw"},
    )
    with urllib.request.urlopen(req_202, timeout=5) as r202:
        assert r202.status == 202

    # 5. scope="all" must not cache empty result when a guild returned 202 (even with err_n == 0)
    suser_cog.clear_search_caches()
    monkeypatch.setattr(suser_cog, "GUILD_PACE_RANGE", (0.0, 0.0))
    monkeypatch.setattr(suser_cog, "_fetch_guilds", lambda tok, force_refresh=False: ([{"id": "111", "name": "WarmingGuild"}], 200, ""))
    monkeypatch.setattr(suser_cog, "_search_relationships_and_dms", lambda tok, q, cancel_event=None, force_refresh=False: [])
    monkeypatch.setattr(suser_cog, "_search_guild_members", lambda *a, **k: ([], 202, "indexing"))
    job = suser_cog.start_background_search("tok.cache.test", "all", "nobody", gateway_cb=lambda *a, **k: [])
    deadline = time.time() + 5.0
    while time.time() < deadline:
        snap = suser_cog.get_search_job(job["job_id"])
        if snap and snap.get("pending") is False:
            break
        time.sleep(0.05)
    assert snap and snap.get("pending") is False
    assert snap.get("errors") == 0
    assert suser_cog._QUERY_CACHE == {}


def test_render_supabase_only_loads_and_persists_tokens_without_discord_token_env(tmp_path, monkeypatch):
    import re
    import requests
    from pathlib import Path

    # 1. render.yaml pairs USE_SUPABASE -> "true" without undeclared YAML parser deps
    ry_text = (Path(__file__).resolve().parent.parent / "render.yaml").read_text(encoding="utf-8")
    assert re.search(r'-\s*key:\s*USE_SUPABASE\s*\r?\n\s*value:\s*"?true"?', ry_text)

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "ENV_PATH", str(tmp_path / ".env.missing"))
    monkeypatch.setattr(supabase_db, "_ENV_LOADED", True)
    supabase_db.invalidate_cache()

    try:
        # 1b. Zero-config boot when USE_SUPABASE=true but credentials are not set yet
        monkeypatch.setenv("RENDER", "true")
        monkeypatch.setenv("DOCKER", "1")
        monkeypatch.setenv("USE_SUPABASE", "true")
        for k in ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_ANON_KEY"):
            monkeypatch.delenv(k, raising=False)
        for k in ("DISCORD_TOKEN", "TOKEN", "DISCORD_TOKEN2", "TOKEN2"):
            monkeypatch.delenv(k, raising=False)
        assert supabase_db.is_enabled() is False
        assert utils.read_config() == {}

        # 2. SUPABASE_SERVICE_ROLE_KEY alias + SUPABASE_URL work cleanly without DISCORD_TOKEN or config.txt
        monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
        monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sb_service_role_key")

        sb_rows = {"token": "sb.stored.token", "prefix": "!"}

        def fake_get(url, headers=None, params=None, timeout=None, **kwargs):
            assert url == "https://example.supabase.co/rest/v1/storm_config"
            assert headers.get("apikey") == "sb_service_role_key"
            payload = [{"key": k, "value": v} for k, v in sb_rows.items()]
            return SimpleNamespace(status_code=200, json=lambda: payload, text=json.dumps(payload))

        def fake_post(url, headers=None, params=None, json=None, timeout=None, **kwargs):
            assert url == "https://example.supabase.co/rest/v1/storm_config"
            for row in json or []:
                sb_rows[row["key"]] = row["value"]
            return SimpleNamespace(status_code=201, json=lambda: [], text="")

        monkeypatch.setattr(requests, "get", fake_get)
        monkeypatch.setattr(requests, "post", fake_post)

        assert supabase_db.is_enabled() is True
        cfg = utils.read_config()
        assert supabase_db.last_fetch_ok() is True
        assert cfg["token"] == "sb.stored.token"
        assert cfg["prefix"] == "!"
        assert main.desired_tokens_from_config(cfg) == {1: "sb.stored.token"}

        redacted = web_server._redact_config_for_client(cfg)
        assert redacted["token"] == ""
        assert redacted["token_configured"] is True

        # 3. Clearing or deleting a key in Supabase storm_config overrides stale container config.txt on Render
        utils.write_config({"token": "stale.container.token", "afk_enabled": "true"})
        assert sb_rows["afk_enabled"] == "true"
        sb_rows["token"] = ""
        supabase_db.invalidate_cache()
        refreshed = utils.read_config()
        assert refreshed["token"] == ""
        assert main.desired_tokens_from_config(refreshed) == {}

        # Deleting the row completely from Supabase storm_config removes stale local config.txt key
        del sb_rows["token"]
        supabase_db.invalidate_cache()
        after_delete = utils.read_config()
        assert "token" not in after_delete
        assert main.desired_tokens_from_config(after_delete) == {}
    finally:
        supabase_db.invalidate_cache()


def test_media_extraction_resolve_prefixes_and_soundcloud_fallback(monkeypatch, tmp_path):
    from commands import media_engine, music_command

    # 1. resolve_search_target preserves yt-dlp search schemes and maps sc:/yt:/etc.
    assert media_engine.resolve_search_target("scsearch1:lofi")[0] == "scsearch1:lofi"
    assert media_engine.resolve_search_target("sc:lofi")[0] == "scsearch25:lofi"
    assert media_engine.resolve_search_target("sc:lofi", max_results=1)[0] == "scsearch1:lofi"

    opts = media_engine._build_ydl_base_opts("https://youtube.com/watch?v=123", referer="https://example.com/")
    assert "android_vr" in opts["extractor_args"]["youtube"]["player_client"]
    assert opts["http_headers"]["Referer"] == "https://example.com/"

    # 2. extract_audio_info falls back to scsearch1 when plain YouTube lookup fails
    tried = []

    class _FakeYDL:
        def __init__(self, ydl_opts):
            self.opts = ydl_opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, target, download=False):
            tried.append(target)
            if target.startswith("ytsearch1:"):
                raise RuntimeError("Sign in to confirm you're not a bot")
            if target.startswith("scsearch1:"):
                return {
                    "id": "sc99",
                    "title": "Nujabes Lofi",
                    "uploader": "ChilledBeat",
                    "duration": 140,
                    "view_count": 5000,
                    "webpage_url": "https://soundcloud.com/test/lofi",
                    "url": "https://cf-media.sndcdn.com/stream.mp3",
                    "abr": 128,
                    "acodec": "mp3",
                    "ext": "mp3",
                }
            return None

    import subprocess
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=""))
    info = music_command.extract_audio_info("nujabes beats")
    assert info is not None
    assert info["url"] == "https://soundcloud.com/test/lofi"
    assert info["audio_url"] == "https://cf-media.sndcdn.com/stream.mp3"
    assert tried[0] == "ytsearch1:nujabes beats"
    assert any(t == "scsearch1:nujabes beats" for t in tried)

    # 3. Direct sc: query goes straight to scsearch1 without ytsearch1 prefix corruption
    tried.clear()
    sc_info = music_command.extract_audio_info("sc:midnight vibes")
    assert sc_info is not None
    assert tried[0] == "scsearch1:midnight vibes"

    # 4. Download URL builder uses RENDER_EXTERNAL_URL safely
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://stormgod.onrender.com/")
    dl_url = media_engine.build_media_download_url("music", "My Track [abc].mp3")
    assert dl_url == "https://stormgod.onrender.com/api/media/file?type=music&file=My+Track+%5Babc%5D.mp3"


def test_voice_message_build_waveform_and_discord_upload(tmp_path, monkeypatch):
    import base64
    import os
    import shutil
    import subprocess
    import requests
    from commands import voice_engine

    # Generate tiny real WAV sample using ffmpeg if installed, otherwise stub
    assert shutil.which("ffmpeg"), "ffmpeg required on dev/CI for audio transcoding"
    wav_path = tmp_path / "sample.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.3",
            str(wav_path),
        ],
        check=True,
    )

    built = voice_engine.build_ogg_voice_message(str(wav_path))
    try:
        assert built["ok"] is True
        assert os.path.exists(built["ogg_path"])
        assert 0.1 <= built["duration_secs"] <= 1.5
        wf_bytes = base64.b64decode(built["waveform"])
        assert 1 <= len(wf_bytes) <= 256
        assert max(wf_bytes) > 0

        calls = []

        def fake_post(url, headers=None, json=None, timeout=None, **kwargs):
            calls.append(("POST", url, headers or {}, json))
            if url.endswith("/attachments"):
                return SimpleNamespace(
                    status_code=200,
                    text="{}",
                    json=lambda: {
                        "attachments": [{
                            "id": 0,
                            "upload_url": "https://upload.example.invalid/signed/voice.ogg",
                            "upload_filename": "abcd/voice-message.ogg",
                        }]
                    },
                )
            if url.endswith("/messages"):
                return SimpleNamespace(
                    status_code=200,
                    text="{}",
                    json=lambda: {"id": "998877", "flags": json["flags"], "attachments": json["attachments"]},
                )
            raise AssertionError(f"Unexpected POST url: {url}")

        def fake_put(url, headers=None, data=None, timeout=None, **kwargs):
            calls.append(("PUT", url, headers or {}, len(data)))
            return SimpleNamespace(status_code=200, text="")

        monkeypatch.setattr(requests, "post", fake_post)
        monkeypatch.setattr(requests, "put", fake_put)

        res = utils.send_voice_message_to_discord(
            "voice.user.tok",
            "12345",
            built["ogg_path"],
            built["duration_secs"],
            built["waveform"],
        )
        assert res["ok"] is True
        assert len(calls) == 3
        assert calls[0][1].endswith("/channels/12345/attachments")
        assert calls[1][0] == "PUT" and calls[1][2]["Content-Type"] == "audio/ogg"
        assert "Authorization" not in calls[1][2]
        assert calls[2][3]["flags"] == 8192
        assert calls[2][3]["attachments"][0]["uploaded_filename"] == "abcd/voice-message.ogg"
        assert calls[2][3]["attachments"][0]["waveform"] == built["waveform"]
    finally:
        if built.get("ogg_path") and os.path.exists(built["ogg_path"]):
            os.remove(built["ogg_path"])


def test_voice_engine_ogg_opus_demuxer_aead_and_dave_protocol():
    import io
    import struct
    import subprocess
    import nacl.secret
    from commands import voice_engine

    # 1. Pure-Python Ogg Opus frame demuxer strips OpusHead/OpusTags and emits ~10 20ms frames for 0.2s
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2",
            "-c:a", "libopus", "-b:a", "96k", "-ar", "48000", "-ac", "2",
            "-frame_duration", "20", "-page_duration", "20000", "-f", "ogg", "pipe:1",
        ],
        capture_output=True,
        check=True,
    )
    frames = list(voice_engine.iter_ogg_opus_frames(io.BytesIO(proc.stdout)))
    assert len(frames) >= 8
    assert all(not f.startswith(b"OpusHead") and not f.startswith(b"OpusTags") for f in frames)

    # 2. AEAD xchacha20_poly1305_rtpsize packet encryption round-trip matches Discord Voice spec
    secret = b"\x11" * 32
    header = struct.pack(">BBHII", 0x80, 0x78, 7, 960, 4242)
    pkt = voice_engine.encrypt_rtp_aead_xchacha20_poly1305_rtpsize(secret, header, b"opus_payload", nonce_counter=99)
    assert pkt[:12] == header
    assert pkt[-4:] == struct.pack(">I", 99)
    nonce24 = pkt[-4:] + b"\x00" * 20
    pt = nacl.secret.Aead(secret).decrypt(pkt[12:-4], header, nonce24)
    assert pt == b"opus_payload"

    # 3. VoiceManager tracks READY & VOICE_STATE_UPDATE / VOICE_SERVER_UPDATE cleanly
    mgr = voice_engine.VoiceManager()
    mgr.ingest_gateway_event(
        "tok.vc.1",
        {
            "t": "READY",
            "d": {
                "user": {"id": "100"},
                "guilds": [{
                    "id": "555",
                    "voice_states": [{"guild_id": "555", "user_id": "200", "channel_id": "999", "session_id": "s1"}],
                }],
            },
        },
    )
    assert mgr.find_user_voice_channel("tok.vc.1", "200") == ("555", "999")
    mgr.ingest_gateway_event(
        "tok.vc.1",
        {"t": "VOICE_STATE_UPDATE", "d": {"guild_id": "555", "user_id": "200", "channel_id": None, "session_id": "s1"}},
    )
    assert mgr.find_user_voice_channel("tok.vc.1", "200") is None


def test_web_media_file_download_extract_voice_and_vc_endpoints(tmp_path, monkeypatch):
    import base64
    import io
    import json
    import subprocess
    import threading
    import urllib.error
    import urllib.request
    import wave

    from commands import media_engine, voice_engine

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=tok.web.media\nprefix=.\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))

    music_dir = tmp_path / "downloads" / "music"
    video_dir = tmp_path / "downloads" / "video"
    music_dir.mkdir(parents=True, exist_ok=True)
    video_dir.mkdir(parents=True, exist_ok=True)
    sample_mp3 = music_dir / "track_demo.mp3"
    sample_mp3.write_bytes(b"ID3DEMOAUDIO")
    monkeypatch.setitem(media_engine.DOWNLOAD_DIRS, "music", str(music_dir))
    monkeypatch.setitem(media_engine.DOWNLOAD_DIRS, "video", str(video_dir))

    monkeypatch.setattr(
        voice_engine,
        "send_voice_message_from_source",
        lambda token, channel_id, target, reply_to_message_id=None, referer="": {
            "ok": True,
            "status_code": 200,
            "title": str(target),
            "duration_secs": 1.25,
            "message": {"id": "9001", "flags": 8192},
        },
    )
    monkeypatch.setattr(
        utils,
        "send_voice_message_to_discord",
        lambda tok, cid, ogg_path, duration_secs, waveform_b64, reply_to_message_id=None, timeout=120: {
            "ok": True,
            "status_code": 200,
            "message": {"id": "9002", "flags": 8192},
            "error": "",
        },
    )
    monkeypatch.setattr(
        media_engine,
        "perform_media_search",
        lambda q, max_results=5, timeout=30: (
            [{"title": "Test Track", "uploader": "Artist", "duration_str": "0:30", "url": "https://youtu.be/abc", "source": "YouTube"}],
            q,
            "YouTube",
        ),
    )
    monkeypatch.setattr(
        voice_engine.VOICE_MANAGER,
        "join_vc",
        lambda token, channel_id=None, guild_id=None, user_id=None, timeout=15.0: (
            SimpleNamespace(status_snapshot=lambda: {"guild_id": "111", "channel_id": str(channel_id or "222"), "dave_version": 1, "dave_ready": True, "playing": False, "title": "", "queue_len": 0, "mode": "aead_xchacha20_poly1305_rtpsize"}),
            "",
        ),
    )
    monkeypatch.setattr(
        voice_engine.VOICE_MANAGER,
        "play_in_vc",
        lambda token, query, channel_id=None, guild_id=None, user_id=None, quality="high": {
            "ok": True,
            "channel_id": str(channel_id or "222"),
            "dave_version": 1,
            "track": {"title": "Played Track", "duration_str": "0:30", "source": "YouTube"},
        },
    )
    monkeypatch.setattr(voice_engine.VOICE_MANAGER, "status", lambda token=None: [{"guild_id": "111", "channel_id": "222", "dave_ready": True}])

    httpd = web_server._StormThreadingHTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        # 1. File download serves real bytes & blocks path traversal
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/media/file?type=music&file=track_demo.mp3", timeout=5) as r:
            assert r.status == 200
            assert r.read() == b"ID3DEMOAUDIO"

        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/media/file?type=music&file=../../config.txt", timeout=5)
            assert False, "Expected traversal to be rejected"
        except urllib.error.HTTPError as he:
            assert he.code in (400, 403, 404)

        # 2. Extract API returns results for query
        req_ext = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/media/extract",
            data=json.dumps({"target": "lofi beat"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_ext, timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
            assert d["ok"] is True
            assert len(d["items"]) >= 1

        # 3. Voice Message endpoint (query target AND uploaded audio_b64)
        req_vm = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/media/voice",
            data=json.dumps({"channel_id": "1586006917699076208", "target": "test song"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_vm, timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
            assert d["ok"] is True

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(b"\x01\x02" * 6000)
        req_vm_up = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/media/voice",
            data=json.dumps({
                "channel_id": "1586006917699076208",
                "audio_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
                "filename": "clip.wav",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_vm_up, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
            assert d["ok"] is True

        # 4. VC API status & join/play
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/vc", timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
            assert d["ok"] is True and len(d["sessions"]) == 1

        req_vc = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/vc",
            data=json.dumps({"action": "play", "channel_id": "1586006725654356230", "query": "lofi"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_vc, timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
            assert d["ok"] is True
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_afk_triggers_saved_public_mode_and_sent_replies(tmp_path, monkeypatch):
    import cog_manager
    import utility_controller
    from cogs import saved as saved_cog

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text(
        "token=tok.afk.1\nlistener_id=self\naccess_mode=private\nprefix=.\nafk_enabled=true\nafk_msg=im busy\nafk_msg1=im busy\nautoreply_enabled=true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    monkeypatch.setattr(saved_cog, "DB_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(saved_cog, "DB_PATH", str(tmp_path / "data" / "saved_messages.db"))
    monkeypatch.setattr(utility_controller, "AFK_COOLDOWNS", {}, raising=False)

    # 1. Private vs Public authorization
    assert utils.is_authorized("100", "tok.afk.1", self_id="100") is True
    assert utils.is_authorized("999", "tok.afk.1", self_id="100") is False
    utils.write_config({"access_mode": "public"})
    assert utils.is_authorized("999", "tok.afk.1", self_id="100", is_bot=False) is True
    assert utils.is_authorized("999", "tok.afk.1", self_id="100", is_bot=True) is False
    utils.write_config({"access_mode": "private"})

    # 2. AFK works in DMs AND in Guild @mention/reply while user is online, replying ONLY to that message
    replies = []
    monkeypatch.setattr(
        utility_controller,
        "send_text_to_discord",
        lambda tok, cid, msg, bot=None, reply_to_message_id=None, guild_id=None, mention_replied_user=True: (
            replies.append({"cid": cid, "msg": msg, "reply_to": reply_to_message_id, "guild_id": guild_id}),
            True,
        )[1],
    )
    import commands
    monkeypatch.setattr(commands, "send_text_to_discord", utility_controller.send_text_to_discord, raising=False)

    class _FakeBot:
        class _Gateway:
            class _Session:
                user = {"id": "100", "username": "owner"}
            session = _Session()
        gateway = _Gateway()

        def sendMessage(self, cid, msg, **kwargs):
            replies.append({"cid": cid, "msg": msg, "reply_to": None, "guild_id": None})
            return SimpleNamespace(status_code=200, text="{}")

    bot = _FakeBot()

    class _Ev:
        def __init__(self, d):
            self.raw = {"t": "MESSAGE_CREATE", "d": d}

            class _F:
                message = True
                message_deleted = False

            class _P:
                def auto(_s):
                    return d

            self.event = _F()
            self.parsed = _P()

    # DM from friend -> inline AFK reply
    utility_controller.on_message(
        _Ev({"id": "501", "channel_id": "dm1", "content": "yo", "author": {"id": "202", "username": "friend"}}),
        bot,
        "tok.afk.1",
    )
    assert any(r["reply_to"] == "501" and "im busy" in r["msg"] for r in replies)

    # Guild mention -> inline AFK reply
    utility_controller.on_message(
        _Ev({"id": "502", "channel_id": "ch1", "guild_id": "g1", "content": "hey <@100>", "mentions": [{"id": "100"}], "author": {"id": "303", "username": "pal"}}),
        bot,
        "tok.afk.1",
    )
    assert any(r["reply_to"] == "502" and "im busy" in r["msg"] for r in replies)

    # Guild chatter NOT mentioning owner -> NO AFK reply
    before_chatter = len(replies)
    utility_controller.on_message(
        _Ev({"id": "503", "channel_id": "ch1", "guild_id": "g1", "content": "just talking", "mentions": [], "author": {"id": "404", "username": "other"}}),
        bot,
        "tok.afk.1",
    )
    assert len(replies) == before_chatter

    # 3. Trigger via custom_phrases replies inline to triggering user & populates Sent Replies
    utils.write_config({"custom_phrases": json.dumps([{"phrase": "need help", "reply": "Ask support in #help"}])})
    utility_controller.on_message(
        _Ev({"id": "504", "channel_id": "ch1", "guild_id": "g1", "content": "i need help pls", "mentions": [], "author": {"id": "505", "username": "asker"}}),
        bot,
        "tok.afk.1",
    )
    assert any(r["reply_to"] == "504" and r["msg"] == "Ask support in #help" for r in replies)
    sent_list = web_server.get_sent_replies()
    assert any(x["kind"] == "TRIGGER" and x["trigger"] == "need help" for x in sent_list)
    assert any(x["kind"] == "AFK" for x in sent_list)

    # 4. .afk <msg> enables AFK directly and .save <text> saves without reply
    cm = cog_manager.get_cog_manager()
    cm.bootstrap()
    utility_controller.on_message(
        _Ev({"id": "505", "channel_id": "ch1", "guild_id": "g1", "content": ".afk sleeping rn", "author": {"id": "100", "username": "owner"}}),
        bot,
        "tok.afk.1",
    )
    assert utils.read_config().get("afk_msg") == "sleeping rn"

    utility_controller.on_message(
        _Ev({"id": "506", "channel_id": "ch1", "guild_id": "g1", "content": ".save important note", "author": {"id": "100", "username": "owner"}}),
        bot,
        "tok.afk.1",
    )
    conn = saved_cog._get_conn()
    rows = conn.execute("SELECT * FROM saved_messages").fetchall()
    conn.close()
    assert len(rows) == 1
    assert "important note" in (rows[0]["content"] or rows[0]["note"] or "")


def test_commands_emit_ascii_text_animations_without_images_or_emojis(tmp_path, monkeypatch):
    import cog_manager
    import commands
    import utility_controller

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=tok.ascii.1\nlistener_id=self\nprefix=.\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")

    cm = cog_manager.get_cog_manager()
    cm.bootstrap()

    img_calls = []
    txt_calls = []
    monkeypatch.setattr(utils, "send_image_to_discord", lambda *a, **k: (img_calls.append(a), True)[1])
    monkeypatch.setattr(commands, "send_image_to_discord", utils.send_image_to_discord, raising=False)
    monkeypatch.setattr(utils, "send_text_to_discord", lambda tok, cid, msg, **k: (txt_calls.append(str(msg)), True)[1])
    monkeypatch.setattr(commands, "send_text_to_discord", utils.send_text_to_discord, raising=False)

    class _Bot:
        class _Gateway:
            class _Session:
                user = {"id": "100", "username": "owner"}
            session = _Session()
        gateway = _Gateway()

        def sendMessage(self, cid, msg, **kwargs):
            txt_calls.append(str(msg))
            return SimpleNamespace(status_code=200, text="{}")

    for cmd_str in (".help", ".help core", ".ping", ".status", ".afk status", ".autoreply list", ".donate", ".cog list", ".saved list"):
        commands.execute(cmd_str, ".", {"prefix": "."}, "tok.ascii.1", "888", "100", "owner", _Bot(), lambda *a: None)

    assert len(img_calls) == 0, "Commands must send ASCII text, not PNG card images"
    assert len(txt_calls) >= 9
    for msg in txt_calls:
        # Verify zero emoji characters (blocks pictographs/dingbats/symbols outside basic ASCII + punctuation)
        bad_chars = [ch for ch in msg if ord(ch) > 127 and ch not in "—–…"]
        assert not bad_chars, f"Found non-ASCII/emoji characters {bad_chars!r} in output:\n{msg}"


def test_review_findings_regressions(tmp_path, monkeypatch):
    import json
    import threading
    import urllib.error
    import urllib.request

    import cog_manager
    import commands
    import utility_controller
    from cogs import extract as extract_cog
    from commands import media_engine, music_command, utility_commands, voice_engine

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text(
        "token=tok.rev.1\nlistener_id=*\naccess_mode=private\nprefix=.\n"
        "afk_enabled=true\nafk_msg=busy\nautoreply_enabled=true\nsnipe_enabled=true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    monkeypatch.setattr(utility_commands, "AUTOREPLY_FILE", str(tmp_path / "autoreply.json"))
    monkeypatch.setattr(utility_commands, "AUTOREPLY_DATA", {"enabled": True, "triggers": {}})

    # 1. access_mode=private must override listener_id=*
    assert utils.is_authorized("999", "tok.rev.1", self_id="100") is False
    assert utils.is_authorized("100", "tok.rev.1", self_id="100") is True

    # 2. update_node_state parses string "false" accurately (e.g. .afk off, .trigger off, .snipe off)
    utility_controller.update_node_state("tok.rev.1", {"afk_enabled": "false", "autoreply_enabled": "false", "snipe_enabled": "false"})
    cfg = utils.read_config()
    assert cfg["afk_enabled"] == "false"
    assert cfg["autoreply_enabled"] == "false"
    assert cfg["snipe_enabled"] == "false"

    # 3. Public mode restricts sensitive commands (.saved, .save, .trigger, .dark, .stop, .mq, .vq, .snipe off, .add sticker)
    utils.write_config({"access_mode": "public", "listener_id": "self"})
    cm = cog_manager.get_cog_manager()
    cm.bootstrap()

    class _FakeBot:
        class _Gateway:
            class _Session:
                user = {"id": "100", "username": "owner"}
            session = _Session()
        gateway = _Gateway()

        def sendMessage(self, cid, msg, **kwargs):
            return SimpleNamespace(status_code=200, text="{}")

    bot = _FakeBot()
    for sensitive_cmd in (
        ".saved",
        ".save note",
        ".trigger list",
        ".autoreply list",
        ".dark",
        ".stop",
        ".mq show",
        ".vq show",
        ".snipe off",
        ".add sticker",
    ):
        res = commands.dispatch_command(
            sensitive_cmd.lstrip(".").split()[0],
            sensitive_cmd.lstrip(".").split(),
            sensitive_cmd,
            ".",
            {"prefix": "."},
            "tok.rev.1",
            "888",
            "999",
            "stranger",
            bot,
            utility_controller.update_node_state,
            guild_id="777",
        )
        assert res is not None and "OWNER ONLY" in (res[1] or ""), f"{sensitive_cmd} should be blocked for non-owner in public mode"

    # 4. Arbitrary local path outside DOWNLOAD_DIRS cannot be probed/exfiltrated by .vmsg or play_in_vc
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("TOP_SECRET_DATA", encoding="utf-8")
    probed = []
    monkeypatch.setattr(voice_engine, "build_ogg_voice_message", lambda src, *a, **k: (probed.append(src), {"ok": False, "error": "nope"})[1])
    monkeypatch.setattr(media_engine, "download_media", lambda *a, **k: {"ok": False, "error": "blocked"})
    v_res = voice_engine.send_voice_message_from_source("tok.rev.1", "888", str(secret_file))
    assert str(secret_file) not in probed and v_res["ok"] is False

    # 5. Web trigger delete syncs cleanly with .trigger / get_merged_triggers (not resurrected by autoreply.json)
    utility_commands.handle_autoreply(bot, "tok.rev.1", "888", ["trigger", "add", "bye", "=", "later!"], {"prefix": "."}, utility_controller.update_node_state)
    assert "bye" in utility_commands.get_merged_triggers(utils.read_config())
    # Delete via Web /api/afk (empty custom_phrases)
    monkeypatch.setattr(
        extract_cog,
        "extract_videos_from_url",
        lambda url: {
            "ok": True,
            "url": url,
            "title": "Sample Video Page",
            "source": "Example",
            "duration_str": "0:15",
            "method": "yt-dlp",
            "items": [{"url": "https://cdn.example.com/video.mp4", "kind": "MP4", "quality": "720p"}],
            "error": "",
        },
    )
    httpd = web_server._StormThreadingHTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        # 5a. Web /api/afk clearing custom_phrases clears merged triggers too
        req_afk = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/afk",
            data=json.dumps({"custom_phrases": []}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_afk, timeout=5) as r:
            assert r.status == 200
        assert "bye" not in utility_commands.get_merged_triggers(utils.read_config())

        # 5b. POST /api/media/extract with URL uses extract_videos_from_url's `items`
        req_ex = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/media/extract",
            data=json.dumps({"target": "https://example.com/watch?v=1"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_ex, timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
            assert d["ok"] is True
            assert len(d["items"]) == 1
            assert d["items"][0]["url"] == "https://cdn.example.com/video.mp4"

        # 5c. Malformed audio_b64 returns 400 not 500
        req_bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/media/voice",
            data=json.dumps({"channel_id": "123456", "audio_b64": "%%%NOT_BASE64%%%"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req_bad, timeout=5)
            assert False, "Expected HTTP 400 for malformed audio_b64"
        except urllib.error.HTTPError as he:
            assert he.code == 400
    finally:
        httpd.shutdown()
        httpd.server_close()

    # 6. VoiceManager: status_snapshot includes playing, VOICE_STATE_UPDATE channel_id=None doesn't satisfy join,
    #    .mplay avoids double extract_audio_info calls, and scsearch1 maps to SoundCloud
    sess = voice_engine.DiscordVoiceSession(voice_engine.VOICE_MANAGER, "tok.rev.1", "555", "777", "100", "s1", "vt", "ep")
    snap = sess.status_snapshot()
    assert "playing" in snap and snap["playing"] is False

    # Colon in song title still gets SoundCloud fallback & detect_source_name handles scsearch1
    assert media_engine.detect_source_name("scsearch1") == "SoundCloud"
    seen_targets = []
    monkeypatch.setattr(
        music_command,
        "extract_audio_info",
        lambda q, quality="high": (seen_targets.append(q), {"id": "1", "title": "Re:Zero Opening", "uploader": "Artist", "duration": 60, "duration_str": "1:00", "views": 10, "views_str": "10", "url": "https://sc.example/1", "audio_url": "https://sc.example/1.mp3", "quality": quality, "quality_label": "High", "bitrate": "192k", "acodec": "mp3", "ext": "mp3"})[1],
    )
    monkeypatch.setattr(voice_engine.VOICE_MANAGER, "find_user_voice_channel", lambda *a, **k: ("555", "777"))
    play_calls = []
    monkeypatch.setattr(
        voice_engine.VOICE_MANAGER,
        "play_in_vc",
        lambda *a, **kw: (play_calls.append(kw), {"ok": True, "channel_id": "777", "dave_version": 1, "mode": "aead"})[1],
    )
    music_command.handle_music_play(bot, "tok.rev.1", "888", ["mplay", "Re:Zero", "opening"], {"prefix": "."}, author_id="100", guild_id="555")
    assert len(seen_targets) == 1
    assert play_calls and play_calls[0].get("track_info") is not None

    # 7. Empty bot_id must not auto-reply to own DM messages, and pending join requires non-null channel_id
    dm_replies = []
    monkeypatch.setattr(utility_controller, "send_text_to_discord", lambda *a, **kw: (dm_replies.append(a), True)[1])
    monkeypatch.setattr(utility_controller, "safe_session_user", lambda gw: {})
    monkeypatch.setattr(utility_controller, "get_self_id", lambda tok: "")
    utils.write_config({"afk_enabled": "true", "afk_msg": "away"})

    class _NoIdBot:
        class _Gateway:
            class _Session:
                user = {}
            session = _Session()
        gateway = _Gateway()

    class _EvMsg:
        def __init__(self, d):
            self.raw = {"t": "MESSAGE_CREATE", "d": d}
            class _F: message = True; message_deleted = False
            class _P:
                def auto(_s): return d
            self.event = _F(); self.parsed = _P()

    utility_controller.on_message(
        _EvMsg({"id": "701", "channel_id": "dm1", "content": "hi", "author": {"id": "100", "username": "owner"}}),
        _NoIdBot(),
        "tok.rev.1",
    )
    assert len(dm_replies) == 0

    # Pending VC join ignores stale VOICE_STATE_UPDATE disconnect (channel_id=None)
    mgr = voice_engine.VoiceManager()
    mgr.register_gateway("tok.rev.1", bot, user_id="100")
    tid_k = voice_engine._tok_id("tok.rev.1")
    waiter = {"event": threading.Event(), "session_id": "", "voice_token": "vt", "endpoint": "ep"}
    mgr._pending_joins[(tid_k, "555")] = waiter
    mgr.ingest_gateway_event("tok.rev.1", {"t": "VOICE_STATE_UPDATE", "d": {"guild_id": "555", "user_id": "100", "channel_id": None, "session_id": "s_old"}})
    assert not waiter["event"].is_set()
    mgr.ingest_gateway_event("tok.rev.1", {"t": "VOICE_STATE_UPDATE", "d": {"guild_id": "555", "user_id": "100", "channel_id": "777", "session_id": "s_live"}})
    assert waiter["event"].is_set() and waiter["session_id"] == "s_live"

    # Stopped VoiceSession is pruned by VoiceManager.status()
    sess.stop_event.set()
    mgr._sessions[(tid_k, "555")] = sess
    assert mgr.status("tok.rev.1") == []

    # 8. ascii_ui: patching utils.send_text_to_discord alone must still be honored by send_ascii_animated,
    #    and render_ascii_response with huge footer truncates on whole-line boundaries without breaking code fence or URL
    from commands import ascii_ui
    orig_cmd_send = commands.send_text_to_discord
    monkeypatch.setattr(commands, "send_text_to_discord", orig_cmd_send)
    only_utils_calls = []
    monkeypatch.setattr(utils, "send_text_to_discord", lambda tok, cid, msg, **kw: (only_utils_calls.append(str(msg)), True)[1])
    ascii_ui.send_ascii_animated("real.user.tok", "888", "ping", "PING", ["Latency OK"], extra_text="https://example.com/ok")
    assert len(only_utils_calls) == 1 and "```" in only_utils_calls[0]

    huge_footer = "\n".join(f"- Stream {i}: https://cdn.example.com/very/long/path/segment/{i}/" + ("x" * 240) for i in range(10))
    rendered = ascii_ui.render_ascii_response("LONG RESULT", ["Line A", "Line B", "Line C", "Line D"], extra_text=huge_footer)
    assert len(rendered) <= 1940
    assert rendered.count("```") == 2, f"Broken code fence in:\n{rendered}"
    for url_line in rendered.split("```")[-1].strip().splitlines():
        assert len(url_line) > 250, f"Truncated URL mid-line: {url_line}"

    # 9. NUL byte in target path must cleanly return ok=False without crashing os.path.isfile
    assert voice_engine.send_voice_message_from_source("tok.rev.1", "888", "bad\x00path.mp3")["ok"] is False


def test_awake_engine_url_resolution_ssrf_and_http_ping(tmp_path, monkeypatch):
    import awake_engine

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    (tmp_path / "config.txt").write_text("token=tok.awake.1\n", encoding="utf-8")

    # Public vs unsafe SSRF URL checks
    assert awake_engine.is_safe_public_url("https://stormgod.onrender.com/healthz") is True
    assert awake_engine.is_safe_public_url("https://stormgod.onrender.com") is True
    assert awake_engine.is_safe_public_url("http://127.0.0.1:8085/healthz") is False
    assert awake_engine.is_safe_public_url("http://localhost:8085/healthz") is False
    assert awake_engine.is_safe_public_url("http://169.254.169.254/latest/meta-data/") is False
    assert awake_engine.is_safe_public_url("http://10.0.0.5/healthz") is False
    assert awake_engine.is_safe_public_url("http://100.64.0.1/healthz") is False
    assert awake_engine.is_safe_public_url("http://[::ffff:127.0.0.1]/healthz") is False
    assert awake_engine.is_safe_public_url("https://public.example.com:22/healthz") is False
    assert awake_engine.is_safe_public_url("file:///etc/passwd") is False

    mgr = awake_engine.AwakeManager()
    monkeypatch.setattr(awake_engine, "_resolve_host_ips", lambda host: ["93.184.216.34"])
    # Explicit keep_alive_url > RENDER_EXTERNAL_URL > RENDER_EXTERNAL_HOSTNAME > learned public host
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://demo-app.onrender.com")
    assert mgr.resolve_target_url({}) == "https://demo-app.onrender.com/healthz"

    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "host-only.onrender.com")
    assert mgr.resolve_target_url({}) == "https://host-only.onrender.com/healthz"

    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME", raising=False)
    mgr.observe_request_host("stormgod-custom.onrender.com", scheme="https")
    assert mgr.resolve_target_url({}) == "https://stormgod-custom.onrender.com/healthz"

    # Loopback headers must never be learned as external keep-alive URL
    mgr.observe_request_host("127.0.0.1:8085", scheme="http")
    assert mgr.resolve_target_url({}) == "https://stormgod-custom.onrender.com/healthz"

    # Explicit config keep_alive_url takes priority when valid public URL
    assert mgr.resolve_target_url({"keep_alive_url": "https://my.app.example/healthz"}) == "https://my.app.example/healthz"

    # HTTP ping tracking (success + failure)
    import requests as _req
    ping_urls = []

    def _fake_get(url, headers=None, timeout=10, allow_redirects=False):
        ping_urls.append(url)
        if "fail" in url:
            return SimpleNamespace(status_code=503, text="unavailable")
        return SimpleNamespace(status_code=200, text='{"status":"ok"}')

    monkeypatch.setattr(_req, "get", _fake_get)
    utils.write_config({"keep_alive_url": "https://ok-node.onrender.com/healthz", "awake_enabled": "true"})
    ok_res = mgr.ping_http_now()
    assert ok_res["ok"] is True
    assert ok_res["status_code"] == 200
    assert ping_urls[-1] == "https://ok-node.onrender.com/healthz"

    utils.write_config({"keep_alive_url": "https://fail-node.onrender.com/healthz"})
    bad_res = mgr.ping_http_now()
    assert bad_res["ok"] is False
    assert bad_res["status_code"] == 503
    snap = mgr.status_snapshot()
    assert snap["ping_count"] >= 1 and snap["ping_fail_count"] >= 1

    # DNS rejection fail-closed & updates _last_http_ping_ts so daemon does not spin every 15s
    def _dns_fail(host):
        raise OSError("nxdomain")

    monkeypatch.setattr(awake_engine, "_resolve_host_ips", _dns_fail)
    prev_ts = mgr._last_http_ping_ts
    dns_rej = mgr.ping_http_now()
    assert dns_rej["ok"] is False and mgr._last_http_ping_ts > prev_ts


def test_awake_engine_gateway_watchdog_and_supabase_and_win32_sleep(tmp_path, monkeypatch):
    import awake_engine

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: True)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    monkeypatch.setattr(supabase_db, "get_all_config", lambda use_cache=True: {"token": "tok.wd.1"})
    monkeypatch.setattr(supabase_db, "set_many_config", lambda *a, **k: True)
    (tmp_path / "config.txt").write_text("token=tok.wd.1\n", encoding="utf-8")

    # Supabase lightweight health ping
    db_pings = []
    monkeypatch.setattr(supabase_db, "ping_health", lambda: (db_pings.append(1), True)[1], raising=False)
    mgr = awake_engine.AwakeManager()
    db_res = mgr.ping_supabase_now()
    assert db_res["ok"] is True and len(db_pings) == 1

    # Gateway liveness watchdog heals stalled disconnected slots while sparing healthy ones
    wake = threading.Event()
    rt = main.TokenRuntimeManager(runner=lambda *a: None, wake_event=wake)

    class _FakeGw:
        def __init__(self, connected):
            self.connected = connected
            self.closed = False

        def close(self):
            self.closed = True
            self.connected = False

    healthy_gw = _FakeGw(True)
    stalled_gw = _FakeGw(False)
    now = time.time()
    rt._slots[1] = {
        "slot_id": 1,
        "token": "tok.healthy",
        "stop_event": threading.Event(),
        "done": False,
        "gateway": healthy_gw,
        "thread": SimpleNamespace(is_alive=lambda: True),
        "started_at": now - 200,
    }
    rt._slots[2] = {
        "slot_id": 2,
        "token": "tok.stalled",
        "stop_event": threading.Event(),
        "done": False,
        "gateway": stalled_gw,
        "thread": SimpleNamespace(is_alive=lambda: True),
        "started_at": now - 200,
        "disconnected_since": now - 150,
    }

    restarted = rt.check_and_heal_slots(max_disconnect_sec=90)
    assert restarted == [2]
    assert stalled_gw.closed is True
    assert rt._slots[2]["stop_event"].is_set()
    assert healthy_gw.closed is False and not rt._slots[1]["stop_event"].is_set()
    assert wake.is_set()

    # Startup grace (<30s) is spared; dead worker thread is healed
    grace_gw = _FakeGw(False)
    rt._slots[3] = {"token": "tok.grace", "stop_event": threading.Event(), "done": False, "gateway": grace_gw, "thread": SimpleNamespace(is_alive=lambda: True), "started_at": now - 5, "disconnected_since": 0.0}
    rt._slots[4] = {"token": "tok.dead", "stop_event": threading.Event(), "done": False, "gateway": None, "thread": SimpleNamespace(is_alive=lambda: False), "started_at": now - 50, "disconnected_since": 0.0}
    healed2 = rt.check_and_heal_slots(max_disconnect_sec=90)
    assert healed2 == [4] and grace_gw.closed is False and rt._slots[3]["disconnected_since"] == 0.0

    # Windows sleep prevention sets ES_CONTINUOUS | ES_SYSTEM_REQUIRED and clears on disable
    win_calls = []
    mgr.set_execution_state_fn = lambda flags: win_calls.append(flags) or 1
    monkeypatch.setenv("RENDER", "false")
    monkeypatch.setenv("DOCKER", "0")
    mgr.apply_os_sleep_policy(prevent_sleep=True, platform_name="nt")
    mgr.apply_os_sleep_policy(prevent_sleep=False, platform_name="nt")
    assert len(win_calls) == 2 and (win_calls[0] & 0x80000001) == 0x80000001 and win_calls[1] == 0x80000000


def test_web_server_awake_endpoints_command_and_workflow(tmp_path, monkeypatch):
    import awake_engine
    import commands

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    (tmp_path / "config.txt").write_text("token=tok.web.1\nlistener_id=self\nprefix=.\n", encoding="utf-8")

    # Ensure workflow file & dockerignore hygiene exist
    import os as _os
    repo_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    wf_file = _os.path.join(repo_root, ".github", "workflows", "keep_awake.yml")
    assert _os.path.isfile(wf_file), "Missing .github/workflows/keep_awake.yml"
    wf_text = open(wf_file, "r", encoding="utf-8").read()
    assert "cron:" in wf_text and "workflow_dispatch:" in wf_text and "RENDER_HEALTH_URL" in wf_text
    di_text = open(_os.path.join(repo_root, ".dockerignore"), "r", encoding="utf-8").read()
    assert ".github" in di_text

    # UI presence while preserving single #home-suser-query search box
    idx_html = open(_os.path.join(repo_root, "pages", "index.html"), "r", encoding="utf-8").read()
    set_html = open(_os.path.join(repo_root, "pages", "settings.html"), "r", encoding="utf-8").read()
    assert "home-awake-panel" in idx_html or "home-awake-badge" in idx_html
    assert "settings-awake-card" in set_html

    # Test /api/awake GET & POST on live test HTTPServer
    import requests as _req
    monkeypatch.setattr(_req, "get", lambda *a, **k: SimpleNamespace(status_code=200, text='{"status":"ok"}'))
    monkeypatch.setattr(awake_engine, "_resolve_host_ips", lambda host: ["93.184.216.34"])
    awake_engine.AWAKE_MANAGER._learned_public_url = ""
    srv = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # Unauthenticated /healthz or / without DASHBOARD_PASSWORD with spoofed Host/X-Forwarded-Host must NOT poison _learned_public_url
        req_spoof = urllib.request.Request(
            f"http://127.0.0.1:{port}/healthz",
            headers={"X-Forwarded-Host": "evil-attacker.example", "X-Forwarded-Proto": "http"},
        )
        urllib.request.urlopen(req_spoof, timeout=5)
        assert awake_engine.AWAKE_MANAGER._learned_public_url == ""

        req_spoof_root = urllib.request.Request(
            f"http://127.0.0.1:{port}/",
            headers={"Host": "evil-attacker.example"},
        )
        urllib.request.urlopen(req_spoof_root, timeout=5)
        assert awake_engine.AWAKE_MANAGER._learned_public_url == ""

        r0 = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/awake", timeout=5)
        d0 = json.loads(r0.read().decode("utf-8"))
        assert r0.status == 200 and "enabled" in d0 and "interval_sec" in d0

        # String "false" must disable awake_enabled rather than coerce truthy
        req_str_false = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/awake",
            data=json.dumps({"awake_enabled": "false", "awake_prevent_sleep": "false"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        d_false = json.loads(urllib.request.urlopen(req_str_false, timeout=5).read().decode("utf-8"))
        assert d_false["awake"]["enabled"] is False and d_false["awake"]["prevent_sleep"] is False

        # /api/config must also reject unsafe keep_alive_url (including whitespace/newline padded keys)
        for bad_k in ("keep_alive_url", " keep_alive_url\n"):
            req_cfg_bad = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/config",
                data=json.dumps({bad_k: "http://100.64.0.1/healthz"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                urllib.request.urlopen(req_cfg_bad, timeout=5)
                assert False, f"Expected HTTPError 400 on /api/config with {bad_k!r}"
            except urllib.error.HTTPError as he:
                assert he.code == 400

        # SSRF unsafe URL must return HTTP 400
        req_bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/awake",
            data=json.dumps({"keep_alive_url": "http://127.0.0.1:9999/healthz"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req_bad, timeout=5)
            assert False, "Expected HTTPError 400 for unsafe local keep_alive_url"
        except urllib.error.HTTPError as he:
            assert he.code == 400

        req_ok = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/awake",
            data=json.dumps({"awake_enabled": True, "awake_interval_sec": 300, "keep_alive_url": "https://alive.onrender.com/healthz", "action": "ping"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        r1 = urllib.request.urlopen(req_ok, timeout=5)
        d1 = json.loads(r1.read().decode("utf-8"))
        assert r1.status == 200 and d1["awake"]["enabled"] is True and d1["ping"]["ok"] is True

        # _build_state_snapshot includes awake
        snap = web_server._build_state_snapshot()
        assert "awake" in snap and snap["awake"]["interval_sec"] == 300
    finally:
        srv.shutdown()
        srv.server_close()

    # Test .awake chat command produces ASCII output cleanly
    sent_msgs = []
    monkeypatch.setattr(utils, "send_text_to_discord", lambda tok, cid, msg, **kw: (sent_msgs.append(str(msg)), True)[1])
    monkeypatch.setattr(commands, "send_text_to_discord", utils.send_text_to_discord, raising=False)
    for c in (".awake status", ".awake interval 360", ".awake ping", ".awake off", ".awake on"):
        commands.execute(c, ".", {"prefix": "."}, "tok.web.1", "888", "100", "owner", None, lambda *a: None)
    assert len(sent_msgs) == 5
    for m in sent_msgs:
        assert not [ch for ch in m if ord(ch) > 127 and ch not in "—–…"], m


def test_utils_unified_headers_retry_and_discum_client_sync(tmp_path, monkeypatch):
    import base64
    import discum
    import requests as _req

    # 1. utils.CONFIG_FILE isolation prevents mutating repo config.txt
    custom_cfg = tmp_path / "isolated_cfg.txt"
    monkeypatch.setattr(utils, "CONFIG_FILE", str(custom_cfg), raising=False)
    utils.write_config({"token": "iso.tok.1", "prefix": "!"})
    assert utils.read_config()["token"] == "iso.tok.1"
    assert custom_cfg.exists()

    # 2. discord_api_headers includes modern UA + coherent base64 X-Super-Properties + Origin/Referer
    hdrs = utils.discord_api_headers("iso.tok.1")
    assert "Chrome/131" in hdrs["User-Agent"]
    assert "X-Super-Properties" in hdrs and hdrs["Origin"] == "https://discord.com"
    sp = json.loads(base64.b64decode(hdrs["X-Super-Properties"]).decode("utf-8"))
    assert sp["browser_user_agent"] == hdrs["User-Agent"]
    assert int(sp["client_build_number"]) >= 360000

    # 3. send_text_message_with_id honors 429 retry_after cleanly and recovers
    attempts = []

    def _fake_post(url, headers=None, json=None, timeout=10):
        attempts.append(len(attempts) + 1)
        if len(attempts) == 1:
            return SimpleNamespace(status_code=429, text='{"retry_after": 0.01}', json=lambda: {"retry_after": 0.01})
        return SimpleNamespace(status_code=200, text='{"id": "msg_after_429"}', json=lambda: {"id": "msg_after_429"})

    monkeypatch.setattr(_req, "post", _fake_post)
    ok, mid = utils.send_text_message_with_id("iso.tok.1", "999", "hello retry")
    assert ok is True and mid == "msg_after_429" and len(attempts) == 2

    # 3b. send_text_message_with_id aborts immediately on 401/403 across multi-chunk or bot failure
    class _Bot403:
        def sendMessage(self, *a):
            return SimpleNamespace(status_code=403)
    post_403_calls = []
    monkeypatch.setattr(_req, "post", lambda *a, **k: (post_403_calls.append(1), SimpleNamespace(status_code=403))[1])
    ok_403, _ = utils.send_text_message_with_id("iso.tok.1", "999", "x" * 2500, bot=_Bot403())
    assert ok_403 is False and len(post_403_calls) == 0

    # 3c. get_self_info decodes base64 snowflake fallback when REST lacks id and never caches empty id
    snow_uid = "100200300400500"
    snow_tok = base64.b64encode(snow_uid.encode("utf-8")).decode("ascii").rstrip("=") + ".x.y"
    monkeypatch.setattr(_req, "get", lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: {}))
    utils.self_info_cache.pop(snow_tok, None)
    assert utils.get_self_info(snow_tok)["id"] == snow_uid
    assert snow_tok not in utils.self_info_cache

    # 4. create_discum_client passes unified user_agent and valid CaseInsensitiveDict session headers
    captured_kw = []
    monkeypatch.setattr(discum, "Client", lambda **kw: (captured_kw.append(kw), SimpleNamespace(s=SimpleNamespace(headers={})))[1])
    monkeypatch.delenv("DISCORD_BUILD_NUM", raising=False)
    main.create_discum_client("iso.tok.1")
    assert captured_kw[0]["user_agent"] == utils.DISCORD_USER_AGENT
    assert "x_fingerprint" not in captured_kw[0]
    from requests.structures import CaseInsensitiveDict
    fake_bot = SimpleNamespace(s=SimpleNamespace(headers=CaseInsensitiveDict({"User-Agent": utils.DISCORD_USER_AGENT, "X-Super-Properties": "abc", "X-Fingerprint": "fp123"})))
    hdrs_with_bot = utils.discord_api_headers("iso.tok.1", bot=fake_bot)
    assert hdrs_with_bot["X-Super-Properties"] == "abc" and hdrs_with_bot["X-Fingerprint"] == "fp123"


def test_commands_fixes_search_suser_trigger_say_emoji_sticker_purge_ascii(tmp_path, monkeypatch):
    import base64
    import sys
    import cog_manager
    import commands
    import requests as _req
    from cogs import suser as suser_cog
    from commands import emoji_commands, search_command, sticker_commands, utility_commands

    self_uid = "100200300400500"
    tok_prefix = base64.b64encode(self_uid.encode("utf-8")).decode("ascii").rstrip("=")
    tok_a = f"{tok_prefix}.a.sig1"
    tok_b = f"{tok_prefix}.b.sig2"

    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text(f"token={tok_a}\nlistener_id=self\nprefix=.\n", encoding="utf-8")
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(utils, "CONFIG_FILE", str(cfg_path), raising=False)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda *a, **k: "")
    monkeypatch.setattr(sticker_commands, "STICKER_FILE", str(tmp_path / "stickers.json"))
    monkeypatch.setattr(utility_commands, "AUTOREPLY_FILE", str(tmp_path / "autoreply.json"))

    cm = cog_manager.get_cog_manager()
    cm.bootstrap()

    sent_msgs = []
    monkeypatch.setattr(utils, "send_text_to_discord", lambda tok, cid, msg, **kw: (sent_msgs.append(str(msg)), True)[1])
    monkeypatch.setattr(commands, "send_text_to_discord", utils.send_text_to_discord, raising=False)

    # 1. .search / .google / .find must work cleanly via JSON public APIs (Wikipedia/DDG IA/StackExchange) without emojis
    search_command.SEARCH_CACHE.clear()

    def _fake_search_get(url, params=None, headers=None, timeout=8):
        if "wikipedia.org" in url:
            return SimpleNamespace(
                status_code=200,
                json=lambda: ["python", ["Python (programming language)"], ["High-level language."], ["https://en.wikipedia.org/wiki/Python_(programming_language)"]],
            )
        if "duckduckgo.com" in url:
            return SimpleNamespace(status_code=200, json=lambda: {"Heading": "Python", "AbstractText": "Interpreted language", "AbstractURL": "https://python.org", "RelatedTopics": []})
        return SimpleNamespace(status_code=200, json=lambda: {"items": []})

    with monkeypatch.context() as mp:
        mp.setattr(_req, "get", _fake_search_get)
        for sc in (".search python", ".google python", ".find python"):
            before = len(sent_msgs)
            commands.execute(sc, ".", {"prefix": "."}, tok_a, "888", self_uid, "owner", None, lambda *a: None)
            assert len(sent_msgs) == before + 1
            assert "COMMAND NOT FOUND" not in sent_msgs[-1]
            assert "Python" in sent_msgs[-1]
            assert not [ch for ch in sent_msgs[-1] if ord(ch) > 127 and ch not in "—–…"]
    utils.self_info_cache.pop(tok_a, None)

    # 2. .suser <name> (1 arg) defaults to "all" scope instead of returning USAGE error
    bg_threads = []
    live_suser = sys.modules.get("stormgod_cog_suser") or suser_cog
    for _mod in {suser_cog, live_suser}:
        monkeypatch.setattr(_mod, "_fetch_guilds", lambda t: ([{"id": "1", "name": "TestSrv"}], 200, ""))
        monkeypatch.setattr(_mod, "scan_guilds_gently", lambda t, g, q, **kw: ([("1", "TestSrv", [{"user": {"id": "77", "username": "rayzien", "global_name": "Rayzien"}, "nick": ""}])], 1, 0, ""))
        monkeypatch.setattr(_mod, "_search_relationships_and_dms", lambda t, q: [])
    orig_thread = threading.Thread

    def _capture_thread(*a, **kw):
        t = orig_thread(*a, **kw)
        bg_threads.append(t)
        return t

    for _mod in {suser_cog, live_suser}:
        monkeypatch.setattr(_mod.threading, "Thread", _capture_thread)
    before = len(sent_msgs)
    commands.execute(".suser rayzien", ".", {"prefix": "."}, tok_a, "888", self_uid, "owner", None, lambda *a: None)
    for t in bg_threads:
        t.join(timeout=3)
    combined_suser = "\n".join(sent_msgs[before:])
    assert "USER FINDER USAGE" not in combined_suser
    assert "rayzien" in combined_suser.lower()
    assert not [ch for ch in combined_suser if ord(ch) > 127 and ch not in "—–…"]

    # 3. .trigger add supports '->' and '=>' and '|' cleanly
    utility_commands.AUTOREPLY_DATA["triggers"] = {}
    for trig_cmd in (".trigger add ping -> pong", ".trigger add wave => hi", ".trigger add pipe | answer"):
        before = len(sent_msgs)
        commands.execute(trig_cmd, ".", {"prefix": "."}, tok_a, "888", self_uid, "owner", None, lambda *a: None)
        assert "SYNTAX ERROR" not in sent_msgs[-1], f"{trig_cmd} failed: {sent_msgs[-1]}"
    merged = utility_commands.get_merged_triggers()
    assert merged["ping"] == "pong" and merged["wave"] == "hi" and merged["pipe"] == "answer"

    # 4. .say preserves spacing and falls back cleanly when bot.sendMessage fails
    class _BrokenBot:
        def sendMessage(self, *a, **k):
            raise RuntimeError("socket down")

    before = len(sent_msgs)
    commands.execute(".say   keep   spaces", ".", {"prefix": "."}, tok_a, "888", self_uid, "owner", _BrokenBot(), lambda *a: None)
    assert sent_msgs[-1] == "keep   spaces"

    # 5. emoji_commands cache isolation across tokens + REST fallback on send
    emoji_commands.EMOJI_CACHE.clear()
    utils.clear_discord_rest_state(tok_a)
    utils.clear_discord_rest_state(tok_b)

    def _fake_emoji_get(url, headers=None, timeout=10):
        tok = (headers or {}).get("Authorization", "")
        if url.endswith("/users/@me/guilds"):
            gid = "gA" if tok == tok_a else "gB"
            return SimpleNamespace(status_code=200, json=lambda: [{"id": gid, "name": f"Guild_{gid}"}])
        if "/emojis" in url:
            ename = "alpha_only" if "gA" in url else "beta_only"
            return SimpleNamespace(status_code=200, json=lambda: [{"id": "111", "name": ename, "animated": False}])
        return SimpleNamespace(status_code=404, json=lambda: {})

    monkeypatch.setattr(_req, "get", _fake_emoji_get)
    em_a = emoji_commands._build_full_cache(tok_a, force_refresh=True)
    em_b = emoji_commands._build_full_cache(tok_b, force_refresh=True)
    assert any(e["name"] == "alpha_only" for glist in em_a.values() for e in glist)
    assert not any(e["name"] == "alpha_only" for glist in em_b.values() for e in glist)
    assert any(e["name"] == "beta_only" for glist in em_b.values() for e in glist)
    # .e alpha_only with failing bot falls back cleanly via REST send_text_to_discord
    before = len(sent_msgs)
    commands.execute(".e alpha_only", ".", {"prefix": "."}, tok_a, "888", self_uid, "owner", _BrokenBot(), lambda *a: None)
    assert "cdn.discordapp.com/emojis/111.png" in sent_msgs[-1]

    # 6. sticker_commands falls back via REST send_text_to_discord when bot.sendMessage fails
    sticker_commands.save_sticker_collection({"servers": {"g1": {"name": "Guild 1", "stickers": [{"id": "222", "name": "wave", "url": "https://cdn.discordapp.com/stickers/222.png"}]}}})
    commands.execute(".sticker wave", ".", {"prefix": "."}, tok_a, "888", self_uid, "owner", _BrokenBot(), lambda *a: None)
    assert "cdn.discordapp.com/stickers/222.png" in sent_msgs[-1]

    # 7. .purge prioritizes self_id over caller author_id, honors 429 on GET+DELETE, supports multi-channel .purge all, and stops on 401/403
    from commands import purge_commands
    purge_del_calls = []
    get_hits = []

    def _fake_purge_get(url, headers=None, timeout=10):
        get_hits.append(url)
        if len(get_hits) == 1:
            return SimpleNamespace(status_code=429, json=lambda: {"retry_after": 0.01})
        return SimpleNamespace(
            status_code=200,
            json=lambda: [
                {"id": "m_other", "author": {"id": "777777"}},
                {"id": "m1", "author": {"id": self_uid}},
                {"id": "m2", "author": {"id": self_uid}},
                {"id": "m3", "author": {"id": self_uid}},
            ],
        )

    def _fake_purge_del(url, headers=None, timeout=10):
        purge_del_calls.append(url.split("/")[-1])
        if len(purge_del_calls) == 1:
            return SimpleNamespace(status_code=429, json=lambda: {"retry_after": 0.01})
        if len(purge_del_calls) == 2:
            return SimpleNamespace(status_code=204)
        return SimpleNamespace(status_code=401)

    monkeypatch.setattr(_req, "get", _fake_purge_get)
    monkeypatch.setattr(_req, "delete", _fake_purge_del)
    monkeypatch.setattr(purge_commands.time, "sleep", lambda s: None)
    # Caller author_id='777777' must NOT delete 'm_other'; must delete self_uid's m1/m2 and stop on 401
    p_lines, p_title, _ = purge_commands.handle_purge(_BrokenBot(), tok_a, "888", "777777", [".purge", "3"], {"prefix": "."})
    assert purge_del_calls == ["m1", "m1", "m2"]
    assert "401" in "\n".join(p_lines)

    # Multi-channel .purge all iterates target_channel + channel_id
    all_gets = []
    monkeypatch.setattr(_req, "get", lambda u, **kw: (all_gets.append(u), SimpleNamespace(status_code=200, json=lambda: []))[1])
    purge_commands.handle_purge(_BrokenBot(), tok_a, "888", self_uid, [".purge", "all"], {"prefix": ".", "target_channel": "111,222"})
    assert any("channels/111/" in u for u in all_gets) and any("channels/222/" in u for u in all_gets) and any("channels/888/" in u for u in all_gets)

    # 8. .history & .cog list contain zero Unicode emojis
    for c in (".history", ".cog list"):
        before = len(sent_msgs)
        commands.execute(c, ".", {"prefix": "."}, tok_a, "888", self_uid, "owner", _BrokenBot(), lambda *a: None)
        assert not [ch for ch in sent_msgs[-1] if ord(ch) > 127 and ch not in "—–…"], f"{c} leaked unicode: {sent_msgs[-1]}"
