import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_text_tools_ascii_mock_spoiler_embed_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.txt.1\nlistener_id=self\nprefix=.\ntext_ascii_width=40\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr.load_cog("c-text-tools")
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    # .ascii
    lines, title, txt = commands.dispatch_command(
        "ascii", ["ascii", "HI"], ".ascii HI", ".", {"prefix": "."}, "tok.txt.1",
        "chan1", "111222333", "Tester", None, lambda *a, **k: None,
    )
    assert "ASCII" in title
    assert len(lines) >= 4
    joined = "\n".join(lines)
    assert "#" in joined or "@" in joined or "*" in joined
    assert all(ord(c) < 128 for c in joined + txt)

    # .mock
    lines2, title2, txt2 = commands.dispatch_command(
        "mock", ["mock", "hello", "world"], ".mock hello world", ".", {"prefix": "."}, "tok.txt.1",
        "chan1", "111222333", "Tester", None, lambda *a, **k: None,
    )
    assert "MOCK" in title2
    assert txt2 == "hElLo WoRlD"

    # .spoiler
    lines3, title3, txt3 = commands.dispatch_command(
        "spoiler", ["spoiler", "top", "secret"], ".spoiler top secret", ".", {"prefix": "."}, "tok.txt.1",
        "chan1", "111222333", "Tester", None, lambda *a, **k: None,
    )
    assert "||" in txt3 and "top secret" in txt3

    lines3w, _, txt3w = commands.dispatch_command(
        "spoiler", ["spoiler", "word", "hi", "yo"], ".spoiler word hi yo", ".", {"prefix": "."}, "tok.txt.1",
        "chan1", "111222333", "Tester", None, lambda *a, **k: None,
    )
    assert "||hi|| ||yo||" in txt3w

    # .embed
    lines4, title4, txt4 = commands.dispatch_command(
        "embed", ["embed", "Alert", "|", "Server", "Live", "|", "v1"], ".embed Alert | Server Live | v1", ".", {"prefix": "."}, "tok.txt.1",
        "chan1", "111222333", "Tester", None, lambda *a, **k: None,
    )
    assert "ALERT" in title4.upper() or any("Alert" in l for l in lines4)
    assert any("Server Live" in l for l in lines4)
