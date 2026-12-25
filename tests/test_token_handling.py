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





