import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_productivity_math_sandbox_sqlite_upload_security_and_stats(tmp_path, monkeypatch):
    import cogs._shared as shared

    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(shared, "DB_PATH", str(tmp_path / "data" / "storm_modules.db"))
    shared.init_db()
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.prod.1\nlistener_id=self\naccess_mode=public\nprefix=.\nprod_allow_code_run=true\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333444555666")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-productivity")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-productivity"]
    up_dir = tmp_path / "uploads"
    up_dir.mkdir()
    (up_dir / "report.txt").write_text("safe payload", encoding="utf-8")
    monkeypatch.setattr(cog_mod, "UPLOADS_DIR", str(up_dir))
    monkeypatch.setattr(cog_mod, "DOWNLOADS_DIR", str(tmp_path / "downloads"))
    sent_files = []
    monkeypatch.setattr(cog_mod, "_send_local_file", lambda tok, cid, fp, cap, bot=None: sent_files.append((cid, fp)) or True)
    sent_msgs = []
    monkeypatch.setattr(cog_mod, "_send_direct_text", lambda tok, cid, txt, bot=None: sent_msgs.append((cid, txt)) or True)

    # 1. .calc safe math & rejects code injection
    lc, _, tc = commands.dispatch_command("calc", ["calc", "sqrt(144)", "+", "2^3"], ".calc sqrt(144) + 2**3", ".", {"prefix": "."}, "tok.prod.1", "c1", "555", "User", None, lambda *a, **k: None)
    assert "20" in tc
    lc_bad, _, tc_bad = commands.dispatch_command("calc", ["calc", "__import__('os').system('echo x')"], ".calc __import__('os').system('echo x')", ".", {"prefix": "."}, "tok.prod.1", "c1", "555", "User", None, lambda *a, **k: None)
    assert "error" in tc_bad.lower() or "unsafe" in tc_bad.lower()

    # 2. .jsonfmt & .regex
    lj, _, tj = commands.dispatch_command("jsonfmt", ["jsonfmt", '{"b":2,"a":1}'], '.jsonfmt {"b":2,"a":1}', ".", {"prefix": "."}, "tok.prod.1", "c1", "555", "User", None, lambda *a, **k: None)
    assert '  "b": 2' in tj
    lr, _, tr = commands.dispatch_command("regex", ["regex", r"(\d+)-(\w+)", "|", "id 42-storm ok"], ".regex (\\d+)-(\\w+) | id 42-storm ok", ".", {"prefix": "."}, "tok.prod.1", "c1", "555", "User", None, lambda *a, **k: None)
    assert "42-storm" in "\n".join(lr)

    # 3. .run owner-only & isolated Python subprocess without parent secrets
    _, blk_run, _ = commands.dispatch_command("run", ["run", "py", "print(6*7)"], ".run py print(6*7)", ".", {"prefix": "."}, "tok.prod.1", "c1", "555", "Stranger", None, lambda *a, **k: None)
    assert "OWNER" in blk_run.upper()
    l_run, _, t_run = commands.dispatch_command("run", ["run", "py", "import os; print(6*7, os.environ.get('DISCORD_TOKEN','NONE'))"], ".run py import os; print(6*7, os.environ.get('DISCORD_TOKEN','NONE'))", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "42 NONE" in t_run

    # 4. .todo, .habit, .note real SQLite CRUD
    commands.dispatch_command("todo", ["todo", "add", "work", "|", "Write", "tests"], ".todo add work | Write tests", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    lt1, _, _ = commands.dispatch_command("todo", ["todo", "list"], ".todo list", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "Write tests" in "\n".join(lt1)
    commands.dispatch_command("todo", ["todo", "done", "1"], ".todo done 1", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    with shared.get_conn() as conn:
        assert conn.execute("SELECT done FROM todos WHERE id=1").fetchone()[0] == 1

    commands.dispatch_command("habit", ["habit", "log", "reading"], ".habit log reading", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    lh, _, _ = commands.dispatch_command("habit", ["habit", "list"], ".habit list", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "reading" in "\n".join(lh).lower() and "streak=1" in "\n".join(lh).lower()

    commands.dispatch_command("note", ["note", "add", "Deploy", "|", "infra", "|", "Use", "Supabase", "RLS"], ".note add Deploy | infra | Use Supabase RLS", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    ln, _, _ = commands.dispatch_command("note", ["note", "search", "Supabase"], ".note search Supabase", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "Deploy" in "\n".join(ln)

    # 5. .upload traversal blocked, valid relative file succeeds
    _, _, bad_up = commands.dispatch_command("upload", ["upload", "../config.txt"], ".upload ../config.txt", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "escapes" in bad_up.lower() or "not found" in bad_up.lower() or "blocked" in bad_up.lower()
    assert len(sent_files) == 0

    commands.dispatch_command("upload", ["upload", "report.txt"], ".upload report.txt", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert len(sent_files) == 1 and sent_files[0][1].endswith("report.txt")

    # 6. .sysstats runs cleanly on real host
    lsys, _, _ = commands.dispatch_command("sysstats", ["sysstats"], ".sysstats", ".", {"prefix": "."}, "tok.prod.1", "c1", "111222333444555666", "Owner", None, lambda *a, **k: None)
    assert "Disk" in "\n".join(lsys) and "RAM" in "\n".join(lsys)
