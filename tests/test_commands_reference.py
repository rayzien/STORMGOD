import json
import os
import threading
import urllib.request
from http.server import HTTPServer

import cog_manager
from commands import help_command
import supabase_db
import utils
import web_server


def test_commands_reference_includes_builtins_cogs_and_examples(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.txt"
    cfg_path.write_text("token=ref.test.tok\nprefix=!\n", encoding="utf-8")

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(web_server, "read_config", utils.read_config)
    monkeypatch.setattr(web_server, "write_config", utils.write_config)
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    monkeypatch.setattr(supabase_db, "get_env_discord_token", lambda: "")

    mgr = cog_manager.get_cog_manager()
    mgr.bootstrap()

    ref = help_command.get_commands_reference(prefix="!")
    assert isinstance(ref, dict)
    assert ref["prefix"] == "!"
    cmds = ref["commands"]
    assert len(cmds) >= 95

    by_name = {c["name"]: c for c in cmds}
    for expected in (
        "help", "ping", "purge", "mdl", "msearch", "vdl", "vmsg", "extract",
        "save", "like", "suser", "e", "sticker", "cog",
        "ascii", "crypto", "rp", "av", "macro", "firstmsg", "perms", "calc",
        "snowflake", "whois", "usercheck", "exif",
    ):
        assert expected in by_name, f"Missing command '{expected}' in reference"

    for c in cmds:
        assert c["desc"].strip()
        assert c["usage"].strip().startswith("!")
        assert isinstance(c["examples"], list) and len(c["examples"]) >= 1
        assert all(isinstance(ex, str) and ex.strip().startswith("!") for ex in c["examples"])
        assert all(ord(ch) < 128 for ch in (c["desc"] + c["usage"] + "".join(c["examples"])))

    server = HTTPServer(("127.0.0.1", 0), web_server.CustomHTTPRequestHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/commands/reference", timeout=5) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["ok"] is True
        assert payload["prefix"] == "!"
        assert payload["total"] == len(payload["commands"])
        assert len(payload["categories"]) >= 6
    finally:
        server.shutdown()
        server.server_close()

    about_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pages", "about.html")
    with open(about_path, "r", encoding="utf-8") as f:
        about_html = f.read()
    assert 'id="about-cmd-search"' in about_html
    assert "/api/commands/reference" in about_html
