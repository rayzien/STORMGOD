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


def test_c_chat_utils_commands_and_export_confinement(tmp_path, monkeypatch):
    import cogs._shared as shared

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.chat.1\nlistener_id=self\naccess_mode=public\nprefix=.\ntranslate_target_lang=en\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333444555666")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-chat-utils")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-chat-utils"]
    monkeypatch.setattr(cog_mod, "EXPORTS_DIR", str(tmp_path / "exports"))

    def fake_discord_req(method, token, path, params=None, body=None, bot=None):
        if path == "/channels/9001/messages" and params and params.get("after") == "0":
            return 200, [{"id": "100001", "content": "very first hi!", "timestamp": "2024-01-01T00:00:00Z", "author": {"username": "founder"}}]
        if path == "/channels/9001/messages":
            return 200, [
                {"id": "2002", "content": "second msg", "timestamp": "2026-01-01T00:00:02Z", "author": {"id": "5", "username": "bob"}},
                {"id": "2001", "content": "first exported", "timestamp": "2026-01-01T00:00:01Z", "author": {"id": "6", "username": "alice"}},
            ]
        if path == "/users/@me/guilds":
            return 200, [{"id": "777", "name": "TestGuild", "vanity_url_code": "testg"}]
        if path == "/guilds/777/invites":
            return 200, [{"code": "inv999"}]
        if "/users/888999000111222333/profile" in path:
            return 200, {
                "user": {"id": "888999000111222333", "username": "mutualdude"},
                "mutual_guilds": [{"id": "777", "nick": "Muty"}],
            }
        if path == "/users/888999000111222333/relationships":
            return 200, [{"id": "555", "username": "sharedpal"}]
        if "/typing" in path:
            return 204, {}
        return 200, {}

    monkeypatch.setattr(cog_mod, "_discord_req", fake_discord_req)

    # 1. .firstmsg
    lns, ttl, txt = commands.dispatch_command(
        "firstmsg", ["firstmsg"], ".firstmsg", ".", {"prefix": "."}, "tok.chat.1",
        "9001", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777",
    )
    assert "https://discord.com/channels/777/9001/100001" in txt

    # 2. Ghost ping capture via hooks + .ghostping
    mgr.emit_hook(
        "on_message",
        {
            "id": "gp99",
            "channel_id": "9001",
            "guild_id": "777",
            "content": "hey <@111222333444555666> look",
            "mentions": [{"id": "111222333444555666"}],
            "author": {"id": "444", "username": "Sneaky"},
        },
        None,
        "tok.chat.1",
    )
    mgr.emit_hook("on_message_delete", {"id": "gp99", "channel_id": "9001"}, None, "tok.chat.1")
    lgp, _, tgp = commands.dispatch_command(
        "ghostping", ["ghostping"], ".ghostping", ".", {"prefix": "."}, "tok.chat.1",
        "9001", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    assert "Sneaky" in "\n".join(lgp)

    # 3. .exportchat owner-only & confined JSON/TXT output
    _, blk_title, _ = commands.dispatch_command(
        "exportchat", ["exportchat", "2", "json"], ".exportchat 2 json", ".", {"prefix": "."},
        "tok.chat.1", "9001", "999", "Stranger", None, lambda *a, **k: None,
    )
    assert "OWNER" in blk_title.upper()

    lex, tex, txtex = commands.dispatch_command(
        "exportchat", ["exportchat", "2", "json"], ".exportchat 2 json", ".", {"prefix": "."},
        "tok.chat.1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    exp_files = list((tmp_path / "exports").glob("chat_9001_*.json"))
    assert len(exp_files) == 1
    exported_data = json.loads(exp_files[0].read_text(encoding="utf-8"))
    assert len(exported_data) == 2

    # 4. .srvbackup & .mutuals
    lsb, tsb, _ = commands.dispatch_command(
        "srvbackup", ["srvbackup"], ".srvbackup", ".", {"prefix": "."},
        "tok.chat.1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    assert (tmp_path / "exports" / "servers_backup.json").exists()

    lmu, tmu, _ = commands.dispatch_command(
        "mutuals", ["mutuals", "888999000111222333"], ".mutuals 888999000111222333", ".", {"prefix": "."},
        "tok.chat.1", "9001", "111222333444555666", "Owner", None, lambda *a, **k: None,
    )
    assert "777" in "\n".join(lmu) and "sharedpal" in "\n".join(lmu)
