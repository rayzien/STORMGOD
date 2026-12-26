import json
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_macros_and_autoreact_persists_and_reacts(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.mac.1\nlistener_id=self\naccess_mode=public\nprefix=.\nmacros_auto_expand=true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-macros")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-macros"]
    http_calls = []
    monkeypatch.setattr(cog_mod, "_discord_req", lambda method, token, path, body=None, bot=None: http_calls.append((method, path, body)) or (200, {}))

    # Stranger blocked in public mode
    _, blk_title, _ = commands.dispatch_command(
        "macro", ["macro", "add", "brb", "=>", "Be right back!"], ".macro add brb => Be right back!",
        ".", {"prefix": "."}, "tok.mac.1", "c1", "999888777", "Stranger", None, lambda *a, **k: None,
    )
    assert "OWNER" in blk_title.upper()

    # Owner adds macro & autoreact rule
    commands.dispatch_command(
        "macro", ["macro", "add", "brb", "=>", "I will be right back soon."],
        ".macro add brb => I will be right back soon.", ".", {"prefix": "."},
        "tok.mac.1", "c1", "111222333", "Owner", None, lambda *a, **k: None,
    )
    cfg = utils.read_config()
    assert json.loads(cfg["macros_json"])["brb"] == "I will be right back soon."

    commands.dispatch_command(
        "autoreact", ["autoreact", "add", "gg", "=>", "🔥"],
        ".autoreact add gg => 🔥", ".", {"prefix": "."},
        "tok.mac.1", "c1", "111222333", "Owner", None, lambda *a, **k: None,
    )
    assert json.loads(utils.read_config()["autoreact_json"])["gg"] == "🔥"

    # Self message triggers macro edit expansion
    mgr.emit_hook(
        "on_message",
        {"id": "m100", "channel_id": "c1", "content": "brb", "author": {"id": "111222333", "username": "Owner"}},
        None,
        "tok.mac.1",
    )
    assert any(c[0] == "PATCH" and "/channels/c1/messages/m100" in c[1] and c[2]["content"] == "I will be right back soon." for c in http_calls)

    # Other user message matching 'gg' triggers reaction PUT
    mgr.emit_hook(
        "on_message",
        {"id": "m101", "channel_id": "c1", "content": "gg team!", "author": {"id": "444555666", "username": "Friend"}},
        None,
        "tok.mac.1",
    )
    assert any(c[0] == "PUT" and "/channels/c1/messages/m101/reactions/" in c[1] for c in http_calls)
