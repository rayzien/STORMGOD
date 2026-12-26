import os
import sys
from types import SimpleNamespace

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_presence_sets_gateway_rich_presence_and_enforces_owner_only(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.rp.1\nlistener_id=self\naccess_mode=public\nprefix=.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    ok, msg = mgr.load_cog("c-presence")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    sent_payloads = []
    fake_bot = SimpleNamespace(
        gateway=SimpleNamespace(
            session=SimpleNamespace(user={"id": "111222333"}),
            send=lambda p: sent_payloads.append(p),
        )
    )

    # Stranger blocked in public mode
    lines_blk, title_blk, _ = commands.dispatch_command(
        "playing", ["playing", "Chess"], ".playing Chess", ".", {"prefix": "."}, "tok.rp.1",
        "c1", "999888777", "Stranger", fake_bot, lambda *a, **k: None,
    )
    assert "OWNER" in title_blk.upper()
    assert len(sent_payloads) == 0

    # Owner sets Playing with details + button + timestamp
    lines, title, txt = commands.dispatch_command(
        "rp",
        ["rp", "playing", "STORM", "GOD", "|", "Ranked", "Match", "|", "GitHub", "|", "https://github.com/rayzien/STORMGOD"],
        ".rp playing STORM GOD | Ranked Match | GitHub | https://github.com/rayzien/STORMGOD",
        ".", {"prefix": "."}, "tok.rp.1",
        "c1", "111222333", "Owner", fake_bot, lambda *a, **k: None,
    )
    assert "PRESENCE" in title
    assert len(sent_payloads) == 1
    p0 = sent_payloads[0]
    assert p0["op"] == 3
    act = p0["d"]["activities"][0]
    assert act["type"] == 0 and act["name"] == "STORM GOD"
    assert act["details"] == "Ranked Match"
    assert act["timestamps"]["start"] > 0
    assert act["buttons"] == ["GitHub"]
    assert act["metadata"]["button_urls"] == ["https://github.com/rayzien/STORMGOD"]

    # Streaming activity type 1 + URL
    commands.dispatch_command(
        "streaming", ["streaming", "Live", "Coding", "|", "https://twitch.tv/monstercat"],
        ".streaming Live Coding | https://twitch.tv/monstercat", ".", {"prefix": "."},
        "tok.rp.1", "c1", "111222333", "Owner", fake_bot, lambda *a, **k: None,
    )
    assert sent_payloads[-1]["d"]["activities"][0]["type"] == 1
    assert sent_payloads[-1]["d"]["activities"][0]["url"] == "https://twitch.tv/monstercat"

    # Listening type 2 & Clear
    commands.dispatch_command(
        "listening", ["listening", "Synthwave"], ".listening Synthwave", ".", {"prefix": "."},
        "tok.rp.1", "c1", "111222333", "Owner", fake_bot, lambda *a, **k: None,
    )
    assert sent_payloads[-1]["d"]["activities"][0]["type"] == 2

    commands.dispatch_command(
        "rp", ["rp", "clear"], ".rp clear", ".", {"prefix": "."},
        "tok.rp.1", "c1", "111222333", "Owner", fake_bot, lambda *a, **k: None,
    )
    assert sent_payloads[-1]["d"]["activities"] == []
