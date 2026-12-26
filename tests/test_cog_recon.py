import base64
import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_recon_permissions_hidden_roles_steal_invite_webhook_and_trackers(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.rec.1\nlistener_id=self\naccess_mode=public\nprefix=.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333444555666")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-recon")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-recon"]
    posted_emojis = []

    def fake_discord_req(method, token, path, params=None, body=None, bot=None):
        if method == "GET" and path == "/guilds/777":
            return 200, {
                "id": "777",
                "name": "ReconGuild",
                "owner_id": "999",
                "icon": "ic1",
                "banner": "bn1",
                "splash": "sp1",
            }
        if method == "GET" and path == "/guilds/777/roles":
            return 200, [
                {"id": "777", "name": "@everyone", "permissions": str((1 << 10) | (1 << 11)), "position": 0, "color": 0},
                {"id": "778", "name": "Mods", "permissions": str(1 << 13), "position": 2, "color": 0xFF0000},
            ]
        if method == "GET" and path == "/guilds/777/members/111222333444555666":
            return 200, {"user": {"id": "111222333444555666"}, "roles": ["778"]}
        if method == "GET" and path == "/guilds/777/channels":
            return 200, [
                {"id": "901", "name": "public-chat", "type": 0, "permission_overwrites": []},
                {
                    "id": "902",
                    "name": "secret-ops",
                    "type": 0,
                    "permission_overwrites": [
                        {"id": "777", "type": 0, "allow": "0", "deny": str(1 << 10)},
                    ],
                },
            ]
        if method == "GET" and path == "/guilds/777/members":
            return 200, [
                {"user": {"id": "1", "username": "alice", "bot": False}, "roles": []},
                {"user": {"id": "2", "username": "ModBot", "bot": True}, "roles": ["778"]},
            ]
        if method == "GET" and path == "/invites/discord-api":
            return 200, {
                "code": "discord-api",
                "guild": {"id": "500", "name": "Discord Developers", "verification_level": 2},
                "approximate_presence_count": 12000,
                "approximate_member_count": 150000,
            }
        if method == "POST" and path == "/guilds/777/emojis":
            posted_emojis.append(body)
            return 201, {"id": "987654", "name": body["name"]}
        return 404, {"message": "not mocked"}

    monkeypatch.setattr(cog_mod, "_discord_req", fake_discord_req)
    monkeypatch.setattr(cog_mod, "_download_cdn_asset", lambda url: (True, b"\x89PNG\r\n\x1a\nfake", "image/png"))
    monkeypatch.setattr(cog_mod, "_fetch_webhook_url", lambda url: (True, {"id": "123", "name": "HookAlert", "channel_id": "901", "guild_id": "777"}))

    # .perms
    l_p, _, txt_p = commands.dispatch_command(
        "perms", ["perms", "901"], ".perms 901", ".", {"prefix": "."}, "tok.rec.1",
        "901", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777",
    )
    assert "MANAGE_MESSAGES" in "\n".join(l_p)

    # .hiddenchannels
    l_h, _, _ = commands.dispatch_command(
        "hiddenchannels", ["hiddenchannels", "777"], ".hiddenchannels 777", ".", {"prefix": "."},
        "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777",
    )
    assert "secret-ops" in "\n".join(l_h)

    # .roles
    l_r, _, _ = commands.dispatch_command(
        "roles", ["roles", "777"], ".roles 777", ".", {"prefix": "."},
        "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777",
    )
    assert "#FF0000" in "\n".join(l_r).upper()

    # .steal owner-only + upload
    _, blk_t, _ = commands.dispatch_command(
        "steal", ["steal", "<:zap:444555666777888999>"], ".steal <:zap:444555666777888999>", ".", {"prefix": "."},
        "tok.rec.1", "901", "555", "Stranger", None, lambda *a, **k: None, guild_id="777",
    )
    assert "OWNER" in blk_t.upper()

    l_st, _, _ = commands.dispatch_command(
        "steal", ["steal", "<:zap:444555666777888999>"], ".steal <:zap:444555666777888999>", ".", {"prefix": "."},
        "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777",
    )
    assert len(posted_emojis) == 1 and posted_emojis[0]["name"] == "zap"

    # .srvbanner, .botdetect, .webhookinfo, .inviteinfo
    l_sb, _, t_sb = commands.dispatch_command("srvbanner", ["srvbanner", "777"], ".srvbanner 777", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777")
    assert "banners/777/bn1" in t_sb

    l_bd, _, _ = commands.dispatch_command("botdetect", ["botdetect", "777"], ".botdetect 777", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None, guild_id="777")
    assert "ModBot" in "\n".join(l_bd)

    l_wh, _, _ = commands.dispatch_command("webhookinfo", ["webhookinfo", "https://discord.com/api/webhooks/123/secretok"], ".webhookinfo https://discord.com/api/webhooks/123/secretok", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "HookAlert" in "\n".join(l_wh)

    l_iv, _, _ = commands.dispatch_command("inviteinfo", ["inviteinfo", "discord.gg/discord-api"], ".inviteinfo discord.gg/discord-api", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "150,000" in "\n".join(l_iv)

    # .vctrack & .acttrack + real Gateway hooks
    commands.dispatch_command("vctrack", ["vctrack", "add", "333444555666777888"], ".vctrack add 333444555666777888", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None)
    mgr.emit_hook("on_voice_state_update", {"user_id": "333444555666777888", "guild_id": "777", "channel_id": "909"}, None, "tok.rec.1")
    l_vc, _, _ = commands.dispatch_command("vctrack", ["vctrack", "log"], ".vctrack log", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "909" in "\n".join(l_vc)

    commands.dispatch_command("acttrack", ["acttrack", "add", "333444555666777888"], ".acttrack add 333444555666777888", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None)
    mgr.emit_hook("on_presence_update", {"user": {"id": "333444555666777888", "username": "Friend"}, "status": "dnd", "activities": [{"name": "Elden Ring"}]}, None, "tok.rec.1")
    l_act, _, _ = commands.dispatch_command("acttrack", ["acttrack", "log"], ".acttrack log", ".", {"prefix": "."}, "tok.rec.1", "901", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "Elden Ring" in "\n".join(l_act)
