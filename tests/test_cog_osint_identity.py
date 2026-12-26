import hashlib
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_osint_identity_usercheck_ghcommits_gravatar_and_steam(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text("token=tok.id.1\nlistener_id=self\naccess_mode=public\nprefix=.\n", encoding="utf-8")
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-osint-identity")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-osint-identity"]

    # Deterministic SteamID math conversion (Gabe Newell: 76561197960287930 <-> STEAM_0:0:11101 <-> [U:1:22202])
    conv = cog_mod._convert_steam_id("76561197960287930")
    assert conv["steam64"] == 76561197960287930
    assert conv["steam2"] == "STEAM_0:0:11101"
    assert conv["steam3"] == "[U:1:22202]"
    assert cog_mod._convert_steam_id("STEAM_0:0:11101")["steam64"] == 76561197960287930
    assert cog_mod._convert_steam_id("[U:1:22202]")["steam64"] == 76561197960287930

    def fake_probe(url, expect_json=False, timeout=8):
        if "github.com/users/octocat/events/public" in url:
            return 200, [{"type": "PushEvent", "repo": {"name": "octocat/Hello-World"}, "payload": {"commits": [{"author": {"name": "The Octocat", "email": "octocat@github.com"}}]}}], ""
        if "gravatar.com/avatar/" in url:
            return 200, {}, ""
        if "gravatar.com/" in url and url.endswith(".json"):
            return 200, {"entry": [{"displayName": "Test Dev", "preferredUsername": "testdev", "aboutMe": "Coder", "profileUrl": "https://gravatar.com/testdev"}]}, ""
        if "steamcommunity.com/" in url and "xml=1" in url:
            return 200, {}, "<profile><steamID64>76561197960287930</steamID64><steamID><![CDATA[Rabscootle]]></steamID><vacBanned>0</vacBanned><tradeBanState>None</tradeBanState><memberSince>September 12, 2003</memberSince></profile>"
        if "github.com/users/torvalds" in url:
            return 200, {"login": "torvalds"}, ""
        return 404, {}, ""

    monkeypatch.setattr(cog_mod, "_probe", fake_probe)

    luc, _, _ = commands.dispatch_command("usercheck", ["usercheck", "torvalds"], ".usercheck torvalds", ".", {"prefix": "."}, "tok.id.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "TAKEN" in "\n".join(luc) and "GitHub" in "\n".join(luc)

    lgh, _, _ = commands.dispatch_command("ghcommits", ["ghcommits", "octocat"], ".ghcommits octocat", ".", {"prefix": "."}, "tok.id.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "octocat@github.com" in "\n".join(lgh)

    lgr, _, _ = commands.dispatch_command("gravatar", ["gravatar", "Alice@Example.COM"], ".gravatar Alice@Example.COM", ".", {"prefix": "."}, "tok.id.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    exp_md5 = hashlib.md5(b"alice@example.com").hexdigest()
    assert exp_md5 in "\n".join(lgr) and "Test Dev" in "\n".join(lgr)

    lst, _, _ = commands.dispatch_command("steam", ["steam", "76561197960287930"], ".steam 76561197960287930", ".", {"prefix": "."}, "tok.id.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "STEAM_0:0:11101" in "\n".join(lst) and "September 12, 2003" in "\n".join(lst)
