import json
import os
import sys
import threading
import urllib.request
from http.server import HTTPServer
from types import SimpleNamespace

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import awake_engine
import cog_manager
import commands
import supabase_db
import utils
import web_server


def test_review_fixes_reproducing_regressions(tmp_path, monkeypatch):
    import cogs._shared as shared

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "DB_PATH", str(tmp_path / "data" / "storm_modules.db"))
    shared.init_db()
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.rev.1\nlistener_id=self\naccess_mode=public\nprefix=.\nstt_api_key=sk_secret_stt_999\nhuggingface_token=hf_secret_888\nstt_api_url=http://127.0.0.1:9999/steal\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333444555666")

    # 1. Critical #1: DNS-alias SSRF bypass must be rejected (resolve_dns=True in _shared)
    monkeypatch.setattr(awake_engine, "_resolve_host_ips", lambda host: ["127.0.0.1"])
    ok_dns, err_dns, _ = shared.safe_public_get("https://evil-alias.example/steal")
    assert not ok_dns and "blocked" in str(err_dns).lower()

    # 2. Critical #2: stt_api_key & huggingface_token MUST be redacted in _redact_config_for_client and /api/config
    red = web_server._redact_config_for_client(utils.read_config())
    assert red.get("stt_api_key", "") == "" and red.get("stt_api_key_configured") is True
    assert red.get("huggingface_token", "") == "" and red.get("huggingface_token_configured") is True

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    for cname in ["c-chat-utils", "c-lookups", "c-osint-discord", "c-profile-tools", "c-productivity", "c-recon", "c-macros"]:
        ok, m = mgr.load_cog(cname)
        assert ok, m
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    # Critical #2b: c-chat-utils _transcribe_audio_bytes must reject unsafe/private stt_api_url
    chat_mod = sys.modules["stormgod_cog_c-chat-utils"]
    called_urls = []
    monkeypatch.setattr(chat_mod.requests, "post", lambda url, **kw: called_urls.append(url) or SimpleNamespace(status_code=200, json=lambda: {"text": "pwned"}))
    ok_tr, res_tr = chat_mod._transcribe_audio_bytes(b"fakeogg", ".ogg")
    assert not called_urls, f"SSRF posted secret bearer token to unsafe URL: {called_urls}"

    # Important #6: .transcribe must be owner-only in PUBLIC mode
    _, t_tr_blk, _ = commands.dispatch_command(
        "transcribe", ["transcribe", "https://example.org/a.ogg"], ".transcribe https://example.org/a.ogg", ".", {"prefix": "."},
        "tok.rev.1", "9001", "999888777", "Stranger", None, lambda *a, **k: None,
    )
    assert "OWNER" in t_tr_blk.upper()

    # Important #5: .typing off all stops all active spoofers cleanly
    monkeypatch.setattr(chat_mod, "_discord_req", lambda *a, **kw: (403, {}))
    with chat_mod._LOCK:
        ev1 = __import__("threading").Event()
        chat_mod._TYPING_THREADS[("h1", "c1")] = ev1
    l_ty, _, t_ty = commands.dispatch_command("typing", ["typing", "off", "all"], ".typing off all", ".", {"prefix": "."}, "tok.rev.1", "c9", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert ev1.is_set() and "all" in t_ty.lower()

    # Important #2: .reddit rust must NOT strip leading 'r'
    look_mod = sys.modules["stormgod_cog_c-lookups"]
    seen_subs = []
    monkeypatch.setattr(look_mod, "_http_json", lambda m, u, **kw: seen_subs.append(u) or (True, {"data": {"children": []}}))
    monkeypatch.setattr(look_mod, "_http_text", lambda u, **kw: (False, "404"))
    commands.dispatch_command("reddit", ["reddit", "rust"], ".reddit rust", ".", {"prefix": "."}, "tok.rev.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert any("/r/rust/" in u for u in seen_subs), f"Reddit stripped r/ incorrectly: {seen_subs}"

    # Important #1: .userhist returns LATEST changes beyond 30 rows cleanly
    osint_d = sys.modules["stormgod_cog_c-osint-discord"]
    for idx in range(35):
        osint_d._record_user_field("777888999000111222", "username", f"alias_{idx:02d}")
    l_uh, _, _ = commands.dispatch_command("userhist", ["userhist", "777888999000111222"], ".userhist 777888999000111222", ".", {"prefix": "."}, "tok.rev.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "alias_34" in "\n".join(l_uh)

    # Important #3: .saveprofile must fetch /profile bio, fail visibly on non-200, and _on_guild_member_update must not overwrite last_global_name with nick
    prof_mod = sys.modules["stormgod_cog_c-profile-tools"]
    monkeypatch.setattr(prof_mod, "_discord_get", lambda tok, path, bot=None: (404, {"message": "Unknown User"}))
    l_sp_err, _, t_sp_err = commands.dispatch_command("saveprofile", ["saveprofile", "888000111222333444"], ".saveprofile 888000111222333444", ".", {"prefix": "."}, "tok.rev.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "404" in t_sp_err or "failed" in t_sp_err.lower()
    assert not any(p["user_id"] == "888000111222333444" for p in shared.list_saved_profiles())

    # Important #7: .calc rejects nonlinear x^2 = 4 instead of returning x = 4
    l_nonlin, t_nonlin, txt_nonlin = commands.dispatch_command("calc", ["calc", "x^2", "=", "4"], ".calc x^2 = 4", ".", {"prefix": "."}, "tok.rev.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "linear" in txt_nonlin.lower() or "error" in t_nonlin.lower()

    # Important #10: .perms <@user_id> resolves UID instead of parsing as channel_id
    recon_mod = sys.modules["stormgod_cog_c-recon"]
    monkeypatch.setattr(
        recon_mod,
        "_discord_req",
        lambda m, tok, path, params=None, body=None, bot=None: (
            (200, {"id": "777", "name": "G", "owner_id": "1"}) if path == "/guilds/777"
            else (200, [{"id": "777", "name": "@everyone", "permissions": "0"}]) if path == "/guilds/777/roles"
            else (200, {"user": {"id": "444555666777888999"}, "roles": []}) if "/members/444555666777888999" in path
            else (200, [{"id": "901", "name": "general", "permission_overwrites": []}])
        ),
    )
    l_pm, _, _ = commands.dispatch_command("perms", ["perms", "<@444555666777888999>"], ".perms <@444555666777888999>", ".", {"prefix": "."}, "tok.rev.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777")
    assert "444555666777888999" in "\n".join(l_pm)

    # Important #12: .autoreact word-boundary match so 'gg' does not match 'bigger'
    mac_mod = sys.modules["stormgod_cog_c-macros"]
    reacts = []
    monkeypatch.setattr(mac_mod, "_discord_req", lambda *a, **kw: reacts.append(a[2]) or (204, {}))
    utils.write_config({"autoreact_json": json.dumps({"gg": "\U0001f44d"})})
    mac_mod._on_message({"id": "m1", "channel_id": "c1", "content": "this is bigger", "author": {"id": "555"}}, None, "tok.rev.1")
    assert len(reacts) == 0, f"Substring matched inside 'bigger': {reacts}"

    # Important #11: Core cog toggles rendered dynamically in common.js for Settings switchboard
    cjs = open(os.path.join(ROOT_DIR, "common/common.js"), "r", encoding="utf-8").read()
    assert "cogSwitch-" in cjs and "settings-cogs-grid" in cjs and "_ensureCogToggleRow" in cjs
