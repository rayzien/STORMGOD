import io
import os
import sys

from PIL import Image

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def _make_real_jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (64, 48), (120, 40, 80))
    exif = Image.Exif()
    exif[0x010F] = "Canon"          # Make
    exif[0x0110] = "EOS R5"         # Model
    exif[0x0131] = "StormGodTest"   # Software
    exif[0x9003] = "2026:12:26 12:00:00"  # DateTimeOriginal
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


def test_c_osint_media_real_pillow_exif_revimg_wayback_and_gistsearch(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text("token=tok.med.1\nlistener_id=self\naccess_mode=public\nprefix=.\n", encoding="utf-8")
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-osint-media")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-osint-media"]
    jpeg_bytes = _make_real_jpeg_with_exif()

    # SSRF block for .exif private IP
    _, _, txt_bad = commands.dispatch_command(
        "exif", ["exif", "http://127.0.0.1/img.jpg"], ".exif http://127.0.0.1/img.jpg", ".", {"prefix": "."},
        "tok.med.1", "c1", "111222333", "Owner", None, lambda *a, **k: None,
    )
    assert "blocked" in txt_bad.lower() or "unsafe" in txt_bad.lower()

    # Real Pillow EXIF extraction from fetched bytes (including replied attachment)
    monkeypatch.setattr(cog_mod, "safe_public_get", lambda u, **kw: (True, {"url": u, "status": 200, "headers": {}}, jpeg_bytes))
    lex, _, _ = commands.dispatch_command(
        "exif", ["exif"], ".exif", ".", {"prefix": "."},
        "tok.med.1", "c1", "111222333", "Owner", None, lambda *a, **k: None,
        raw_msg={"id": "m1", "referenced_message": {"attachments": [{"url": "https://cdn.discordapp.com/attachments/1/2/photo.jpg"}]}},
    )
    ex_joined = "\n".join(lex)
    assert "Canon" in ex_joined and "EOS R5" in ex_joined and "64x48" in ex_joined

    # .revimg
    lrv, _, trv = commands.dispatch_command(
        "revimg", ["revimg", "https://example.org/pic.png"], ".revimg https://example.org/pic.png", ".", {"prefix": "."},
        "tok.med.1", "c1", "111222333", "Owner", None, lambda *a, **k: None,
    )
    assert "lens.google.com" in trv and "yandex.com" in trv and "tineye.com" in trv

    # .wayback & .gistsearch parser verification
    def fake_json_get(url, params=None, timeout=8):
        if "archive.org/wayback/available" in url:
            return True, {"archived_snapshots": {"closest": {"available": True, "url": "https://web.archive.org/web/20261201000000/https://example.com/", "timestamp": "20261201000000"}}}
        if "web.archive.org/cdx" in url:
            return True, [["timestamp", "original"], ["20020101000000", "https://example.com/"]]
        if "api.github.com/search/repositories" in url:
            return True, {"total_count": 1, "items": [{"full_name": "rayzien/STORMGOD", "html_url": "https://github.com/rayzien/STORMGOD", "description": "Modular selfbot"}]}
        if "api.github.com/users/" in url and "/gists" in url:
            return True, [{"description": "demo snippet", "html_url": "https://gist.github.com/rayzien/abc"}]
        return False, "unmocked"

    monkeypatch.setattr(cog_mod, "_json_get", fake_json_get)
    lwb, _, twb = commands.dispatch_command("wayback", ["wayback", "https://example.com"], ".wayback https://example.com", ".", {"prefix": "."}, "tok.med.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "2002-01-01" in "\n".join(lwb) and "2026-12-01" in "\n".join(lwb)

    lgs, _, tgs = commands.dispatch_command("gistsearch", ["gistsearch", "STORMGOD"], ".gistsearch STORMGOD", ".", {"prefix": "."}, "tok.med.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "rayzien/STORMGOD" in "\n".join(lgs)
