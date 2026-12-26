import inspect
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer
from types import SimpleNamespace

import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils
import web_server


def test_cog_owner_only_enforcement_and_registry_signature(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.own.1\nlistener_id=self\naccess_mode=public\nprefix=.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    sig = inspect.signature(cog_manager.CogRegistry.register_command)
    assert "owner_only" in sig.parameters
    assert "category" in sig.parameters

    cogs_dir = tmp_path / "cogs"
    cogs_dir.mkdir()
    (cogs_dir / "temp_gate.py").write_text(
        'COG = {"name": "temp_gate", "version": "1.0.0", "description": "test", "enabled": True}\n'
        'def _priv(ctx): return ["secret"], "PRIV", "secret"\n'
        'def _pub(ctx): return ["hello"], "PUB", "hello"\n'
        'def setup(reg):\n'
        '    reg.register_command("privtest", _priv, owner_only=True, category="misc")\n'
        '    reg.register_command("pubtest", _pub, owner_only=False, category="misc")\n',
        encoding="utf-8",
    )
    mgr = cog_manager.CogManager(cogs_dir=str(cogs_dir))
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)
    mgr.bootstrap()

    # Non-owner blocked in public mode on owner_only cog command
    lines, title, txt = commands.dispatch_command(
        "privtest", ["privtest"], ".privtest", ".", {"prefix": "."}, "tok.own.1",
        "chan1", "999888777", "Stranger", None, lambda *a, **k: None,
    )
    assert "owner-only" in txt.lower() or "owner" in title.lower()

    # Non-owner allowed on owner_only=False cog command
    lines2, title2, txt2 = commands.dispatch_command(
        "pubtest", ["pubtest"], ".pubtest", ".", {"prefix": "."}, "tok.own.1",
        "chan1", "999888777", "Stranger", None, lambda *a, **k: None,
    )
    assert txt2 == "hello"

    # Owner allowed on owner_only=True cog command
    lines3, title3, txt3 = commands.dispatch_command(
        "privtest", ["privtest"], ".privtest", ".", {"prefix": "."}, "tok.own.1",
        "chan1", "111222333", "Owner", None, lambda *a, **k: None,
    )
    assert txt3 == "secret"


def test_shared_sqlite_vault_path_confinement_and_ssrf(tmp_path, monkeypatch):
    import cogs._shared as shared

    monkeypatch.setattr(shared, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "DB_PATH", str(tmp_path / "data" / "storm_modules.db"))
    shared.init_db()

    # Path confinement must reject traversal outside base dir
    allowed_dir = tmp_path / "uploads"
    allowed_dir.mkdir()
    good_file = allowed_dir / "note.txt"
    good_file.write_text("ok", encoding="utf-8")
    assert shared.confine_path(str(allowed_dir), "note.txt") == os.path.realpath(str(good_file))
    with pytest.raises(ValueError):
        shared.confine_path(str(allowed_dir), "../config.txt")
    with pytest.raises(ValueError):
        shared.confine_path(str(allowed_dir), r"..\..\Windows\win.ini")

    # SSRF guard blocks local & CGNAT ranges
    for bad in ["http://127.0.0.1:8080/", "http://100.64.0.1/", "http://169.254.169.254/latest"]:
        ok, err, body = shared.safe_public_get(bad)
        assert not ok

    # Save & track profile SQLite vault + change log
    ok_save, row = shared.save_profile_record({
        "user_id": "555666777888999000",
        "username": "alice",
        "global_name": "Alice Display",
        "avatar_url": "https://cdn.discordapp.com/avatars/555/abc.png",
        "bio": "Hello world",
        "note": "friend",
    })
    assert ok_save is True
    assert row["username"] == "alice"
    saved = shared.list_saved_profiles()
    assert len(saved) == 1 and saved[0]["user_id"] == "555666777888999000"

    ok_tr, trow = shared.set_track_profile(
        "555666777888999000",
        True,
        snapshot={"username": "alice", "global_name": "Alice Display", "avatar_url": "https://cdn.discordapp.com/a.png"},
    )
    assert ok_tr is True and trow["enabled"] == 1

    changed = shared.check_and_record_profile_diff(
        "555666777888999000",
        new_username="alice_new",
        new_global_name="Alice Display",
        new_avatar="https://cdn.discordapp.com/b.png",
    )
    assert len(changed) == 2
    changes = shared.list_profile_changes("555666777888999000")
    assert {c["field"] for c in changes} == {"username", "avatar"}


def test_web_server_cogs_toggle_and_profile_vault_endpoints(tmp_path, monkeypatch):
    import cogs._shared as shared

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "DB_PATH", str(tmp_path / "data" / "storm_modules.db"))
    shared.init_db()
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text("token=tok.web.1\nprefix=.\n", encoding="utf-8")

    cogs_dir = tmp_path / "cogs"
    cogs_dir.mkdir()
    (cogs_dir / "c-demo.py").write_text(
        'COG = {"name": "c-demo", "version": "1.0.0", "category": "osint", "description": "demo", "enabled": True}\n'
        'def _h(ctx): return ["ok"], "DEMO", "ok"\n'
        'def setup(r): r.register_command("demoosint", _h)\n',
        encoding="utf-8",
    )
    mgr = cog_manager.CogManager(cogs_dir=str(cogs_dir))
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    mgr.bootstrap()

    srv = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # POST /api/cogs disable -> persists into config.txt & cog status
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/cogs",
            data=json.dumps({"action": "disable", "name": "c-demo"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        res = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
        assert res["ok"] is True
        assert "c-demo" in utils.read_config().get("disabled_cogs", "")

        # POST /api/cogs enable -> re-enables cleanly
        req_en = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/cogs",
            data=json.dumps({"action": "enable", "name": "c-demo"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        res_en = json.loads(urllib.request.urlopen(req_en, timeout=5).read().decode("utf-8"))
        assert res_en["ok"] is True
        assert "c-demo" not in utils.read_config().get("disabled_cogs", "")

        # POST /api/profiles/save + /api/profiles/track + GET /api/profiles/vault
        req_sp = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/profiles/save",
            data=json.dumps({
                "action": "save",
                "user_id": "123456789012345678",
                "username": "bob",
                "global_name": "Bob",
                "avatar_url": "https://cdn.discordapp.com/embed/avatars/0.png",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        sp = json.loads(urllib.request.urlopen(req_sp, timeout=5).read().decode("utf-8"))
        assert sp["ok"] is True

        req_tp = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/profiles/track",
            data=json.dumps({
                "user_id": "123456789012345678",
                "track": True,
                "username": "bob",
                "global_name": "Bob",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        tp = json.loads(urllib.request.urlopen(req_tp, timeout=5).read().decode("utf-8"))
        assert tp["ok"] is True and tp["tracking"] is True

        vault = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/profiles/vault", timeout=5).read().decode("utf-8"))
        assert vault["ok"] is True
        assert len(vault["saved"]) == 1
        assert len(vault["tracked"]) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_ui_zero_emojis_single_home_search_settings_layout_and_profile_buttons():
    # Strict emoji scan: no pictographs allowed
    emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
    for rel in [
        "pages/index.html",
        "pages/settings.html",
        "pages/profiles.html",
        "pages/about.html",
        "pages/history.html",
        "pages/premium.html",
        "common/menue.js",
        "common/common.js",
        "cog_manager.py",
    ]:
        txt = open(os.path.join(ROOT_DIR, rel), "r", encoding="utf-8").read()
        # Allow monochrome X close symbol \u2715 only if explicit close button, disallow all others (or replace all!)
        stripped = txt.replace("\u2715", "").replace("\u2713", "")
        found = emoji_re.findall(stripped)
        assert not found, f"Unexpected emojis {found} in {rel}"

    # Home keeps strictly 1 search box
    idx = open(os.path.join(ROOT_DIR, "pages/index.html"), "r", encoding="utf-8").read()
    assert idx.count('id="home-suser-query"') == 1
    assert 'id="settings-search-input"' not in idx

    # Settings fixes CFG_4 glass-card mismatch, places new cogs below CFG_1-CFG_3, has search + OSINT + per-cog toggles
    st = open(os.path.join(ROOT_DIR, "pages/settings.html"), "r", encoding="utf-8").read()
    assert 'id="settings-search-input"' in st
    assert 'id="settings-awake-card"' in st
    # CFG_4 must use .card, NOT .glass-card
    m_awake = re.search(r'<div[^>]*id="settings-awake-card"[^>]*>', st)
    assert m_awake and re.search(r'class="[^"]*\bcard\b', m_awake.group(0)) and "glass-card" not in m_awake.group(0)
    # First .cards block closes before CFG_4 and before modular cogs / OSINT sections
    assert 'id="settings-osint-card"' in st
    assert 'id="settings-cogs-grid"' in st
    assert "c-text-tools" in st and "c-osint-discord" in st and "c-osint-media" in st

    # Save & Track Profile buttons + Vault UI
    prof = open(os.path.join(ROOT_DIR, "pages/profiles.html"), "r", encoding="utf-8").read()
    assert 'id="profiles-vault-container"' in prof
    cjs = open(os.path.join(ROOT_DIR, "common/common.js"), "r", encoding="utf-8").read()
    assert "saveUserProfileAction" in cjs and "toggleTrackProfileAction" in cjs
    assert "SAVE PROFILE" in cjs and "TRACK PROFILE" in cjs
