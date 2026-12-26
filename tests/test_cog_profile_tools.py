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


def test_c_profile_tools_grabbers_save_track_and_gateway_hooks(tmp_path, monkeypatch):
    import cogs._shared as shared

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "DB_PATH", str(tmp_path / "data" / "storm_modules.db"))
    shared.init_db()
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.prof.1\nlistener_id=self\naccess_mode=public\nprefix=.\nprofile_avatar_size=2048\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333444555666")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-profile-tools")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-profile-tools"]

    def fake_discord_get(token, path, bot=None):
        if "/users/999000111222333444/profile" in path or "/users/999000111222333444" == path:
            return 200, {
                "id": "999000111222333444",
                "username": "targetuser",
                "global_name": "Target Name",
                "avatar": "a_livehash99",
                "banner": "banhash88",
                "bio": "Real Discord bio",
            }
        if "/guilds/777888999000111222" == path:
            return 200, {
                "id": "777888999000111222",
                "name": "CyberGuild",
                "icon": "iconhash77",
            }
        return 404, {"message": "Unknown"}

    monkeypatch.setattr(cog_mod, "_discord_get", fake_discord_get)

    # .av & .banner & .srvicon
    l_av, t_av, txt_av = commands.dispatch_command(
        "av", ["av", "999000111222333444"], ".av 999000111222333444", ".", {"prefix": "."},
        "tok.prof.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    assert "a_livehash99.gif?size=2048" in txt_av

    l_bn, t_bn, txt_bn = commands.dispatch_command(
        "banner", ["banner", "999000111222333444"], ".banner 999000111222333444", ".", {"prefix": "."},
        "tok.prof.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    assert "banhash88.png?size=2048" in txt_bn

    l_gi, t_gi, txt_gi = commands.dispatch_command(
        "srvicon", ["srvicon", "777888999000111222"], ".srvicon 777888999000111222", ".", {"prefix": "."},
        "tok.prof.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None,
        guild_id="777888999000111222",
    )
    assert "iconhash77.png?size=2048" in txt_gi

    # Stranger blocked on .saveprofile / .trackprofile in public mode
    _, blk_title, _ = commands.dispatch_command(
        "saveprofile", ["saveprofile", "999000111222333444"], ".saveprofile 999000111222333444", ".", {"prefix": "."},
        "tok.prof.1", "c1", "555555555555555555", "Stranger", None, lambda *a, **k: None,
    )
    assert "OWNER" in blk_title.upper()

    # Owner runs .saveprofile + .trackprofile
    commands.dispatch_command(
        "saveprofile", ["saveprofile", "999000111222333444"], ".saveprofile 999000111222333444", ".", {"prefix": "."},
        "tok.prof.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    assert any(p["user_id"] == "999000111222333444" for p in shared.list_saved_profiles())

    commands.dispatch_command(
        "trackprofile", ["trackprofile", "999000111222333444"], ".trackprofile 999000111222333444", ".", {"prefix": "."},
        "tok.prof.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    assert any(p["user_id"] == "999000111222333444" and p["enabled"] == 1 for p in shared.list_tracked_profiles())

    # Gateway USER_UPDATE hook detects real username/avatar change
    mgr.emit_hook(
        "on_user_update",
        {"id": "999000111222333444", "username": "target_renamed", "global_name": "Target Name", "avatar": "newhash123"},
        None,
        "tok.prof.1",
    )
    changes = shared.list_profile_changes("999000111222333444")
    assert {c["field"] for c in changes} >= {"username", "avatar"}
