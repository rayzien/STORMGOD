import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_osint_discord_snowflake_history_heatmap_badges_invite(tmp_path, monkeypatch):
    import cogs._shared as shared

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "DB_PATH", str(tmp_path / "data" / "storm_modules.db"))
    shared.init_db()
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.osint1\nlistener_id=self\naccess_mode=public\nprefix=.\nosint_track_history=true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333444555666")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-osint-discord")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-osint-discord"]

    def fake_discord_req(method, token, path, params=None, bot=None):
        if "/channels/9001/messages" in path:
            # Target user active heavily at 14:00-18:00 UTC, quiet around 03:00-09:00 UTC (likely UTC+0 / UTC-1 region)
            return 200, [
                {"id": "10", "timestamp": "2026-12-20T14:10:00+00:00", "author": {"id": "777000111222333444"}},
                {"id": "9", "timestamp": "2026-12-20T15:20:00+00:00", "author": {"id": "777000111222333444"}},
                {"id": "8", "timestamp": "2026-12-20T16:30:00+00:00", "author": {"id": "777000111222333444"}},
                {"id": "7", "timestamp": "2026-12-20T16:45:00+00:00", "author": {"id": "777000111222333444"}},
                {"id": "6", "timestamp": "2026-12-20T05:00:00+00:00", "author": {"id": "999999999999999999"}},
            ]
        if path == "/users/777000111222333444/profile":
            return 200, {
                "user": {"id": "777000111222333444", "username": "osinttarget", "public_flags": (1 << 9) | (1 << 22)},  # Early Supporter + Active Developer
                "premium_type": 2,
                "premium_since": "2022-05-01T00:00:00+00:00",
                "badges": [{"id": "early_supporter", "description": "Early Supporter"}],
            }
        if path.startswith("/invites/python"):
            return 200, {
                "code": "python",
                "guild": {
                    "id": "267624335836053506",
                    "name": "Python",
                    "description": "Official Python server",
                    "vanity_url_code": "python",
                    "premium_subscription_count": 48,
                    "features": ["COMMUNITY", "VERIFIED"],
                },
                "approximate_presence_count": 30000,
                "approximate_member_count": 400000,
            }
        return 404, {}

    monkeypatch.setattr(cog_mod, "_discord_req", fake_discord_req)

    # 1. .snowflake (Discord official epoch baseline check on ID 175928847299117063 = 2016-04-30T11:18:25.796 UTC, worker=1, proc=0, inc=7)
    lsf, _, tsf = commands.dispatch_command("snowflake", ["snowflake", "175928847299117063"], ".snowflake 175928847299117063", ".", {"prefix": "."}, "tok.osint1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "2016-04-30" in "\n".join(lsf) and "Worker" in "\n".join(lsf)

    # 2. Passive userhist gateway events + lookup
    mgr.emit_hook("on_user_update", {"id": "777000111222333444", "username": "old_alias", "avatar": "av1"}, None, "tok.osint1")
    mgr.emit_hook("on_user_update", {"id": "777000111222333444", "username": "new_alias", "avatar": "av2"}, None, "tok.osint1")
    luh, _, _ = commands.dispatch_command("userhist", ["userhist", "777000111222333444"], ".userhist 777000111222333444", ".", {"prefix": "."}, "tok.osint1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "old_alias" in "\n".join(luh) and "new_alias" in "\n".join(luh)

    # 3. .heatmap
    lhm, _, _ = commands.dispatch_command("heatmap", ["heatmap", "777000111222333444"], ".heatmap 777000111222333444", ".", {"prefix": "."}, "tok.osint1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "4 msg(s)" in "\n".join(lhm) and "UTC" in "\n".join(lhm)

    # 4. .badges
    lbg, _, _ = commands.dispatch_command("badges", ["badges", "777000111222333444"], ".badges 777000111222333444", ".", {"prefix": "."}, "tok.osint1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "EARLY_SUPPORTER" in "\n".join(lbg) and "ACTIVE_DEVELOPER" in "\n".join(lbg)

    # 5. .inviteresolve
    liv, _, _ = commands.dispatch_command("inviteresolve", ["inviteresolve", "python"], ".inviteresolve python", ".", {"prefix": "."}, "tok.osint1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "COMMUNITY" in "\n".join(liv) and "48" in "\n".join(liv)
