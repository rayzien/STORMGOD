import importlib.util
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


def test_c_lookups_commands_with_real_parsers_and_tz(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.look.1\nlistener_id=self\nprefix=.\nlookup_currency=usd\nlookup_temp_unit=c\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    ok, msg = mgr.load_cog("c-lookups")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    # Timezone conversion must work natively even on Windows without tzdata
    lines_tz, title_tz, txt_tz = commands.dispatch_command(
        "tz", ["tz", "14:00", "UTC", "to", "IST"], ".tz 14:00 UTC to IST", ".", {"prefix": "."},
        "tok.look.1", "c1", "111222333", "Tester", None, lambda *a, **k: None,
    )
    assert "TIMEZONE" in title_tz
    assert "19:30" in txt_tz

    # Mock HTTP transport cleanly only for unit-isolated parsing check of upstream schemas
    cog_mod = sys.modules["stormgod_cog_c-lookups"]

    def fake_http_json(method, url, **kwargs):
        if "coingecko" in url:
            return True, {"bitcoin": {"usd": 95000.5, "usd_24h_change": 2.35}}
        if "finance.yahoo.com" in url:
            return True, {"chart": {"result": [{"meta": {"symbol": "AAPL", "currency": "USD", "regularMarketPrice": 240.2, "chartPreviousClose": 235.0, "exchangeName": "NMS"}}]}}
        if "geocoding-api.open-meteo" in url:
            return True, {"results": [{"name": "London", "country": "United Kingdom", "latitude": 51.5, "longitude": -0.12}]}
        if "api.open-meteo.com" in url:
            return True, {"current_weather": {"temperature": 12.4, "windspeed": 15.2, "weathercode": 3}}
        if "dictionaryapi.dev" in url:
            return True, [{"word": "ephemeral", "meanings": [{"partOfSpeech": "adjective", "definitions": [{"definition": "lasting for a very short time"}]}]}]
        if "api.github.com/repos/" in url and "/commits" not in url:
            return True, {"full_name": "python/cpython", "stargazers_count": 65000, "forks_count": 30000, "open_issues_count": 1500, "language": "Python", "description": "Python programming language", "html_url": "https://github.com/python/cpython"}
        if "/commits" in url:
            return True, [{"sha": "abc1234567", "commit": {"message": "Fix parser edge case"}}]
        if "tvmaze.com" in url:
            return True, {"name": "Breaking Bad", "status": "Ended", "premiered": "2008-01-20", "rating": {"average": 9.2}, "genres": ["Drama", "Crime"], "summary": "<p>Chemistry teacher.</p>", "url": "https://www.tvmaze.com/shows/169/breaking-bad"}
        if "itunes.apple.com" in url:
            return True, {"results": [{"trackName": "Inception", "releaseDate": "2010-07-16T07:00:00Z", "primaryGenreName": "Sci-Fi", "contentAdvisoryRating": "PG-13", "longDescription": "Dream heist film.", "trackViewUrl": "https://example.com/inception"}]}
        if "graphql.anilist.co" in url:
            vars_dict = (kwargs.get("json_body") or {}).get("variables") or {}
            mtype = vars_dict.get("t", "ANIME")
            return True, {"data": {"Media": {"title": {"romaji": "Naruto", "english": "Naruto"}, "episodes": 220 if mtype == "ANIME" else None, "chapters": 700 if mtype == "MANGA" else None, "averageScore": 80, "status": "FINISHED", "description": "Ninja story.", "siteUrl": "https://anilist.co/anime/20"}}}
        if "reddit.com/r/" in url:
            return True, {"data": {"children": [{"data": {"title": "Python 3.13 Released", "score": 4200, "num_comments": 310, "permalink": "/r/python/comments/xyz", "url": "https://python.org"}}]}}
        return False, "unhandled"

    monkeypatch.setattr(cog_mod, "_http_json", fake_http_json)

    for cmd, args_list, expect_sub in [
        ("crypto", ["crypto", "btc"], "95,000.5"),
        ("stock", ["stock", "AAPL"], "240.2"),
        ("weather", ["weather", "London"], "12.4"),
        ("define", ["define", "ephemeral"], "short time"),
        ("github", ["github", "python/cpython"], "65,000"),
        ("reddit", ["reddit", "python"], "Python 3.13 Released"),
        ("tv", ["tv", "Breaking", "Bad"], "Breaking Bad"),
        ("movie", ["movie", "Inception"], "Inception"),
        ("anime", ["anime", "Naruto"], "220"),
        ("manga", ["manga", "Naruto"], "700"),
    ]:
        lns, ttl, txt = commands.dispatch_command(
            cmd, args_list, f".{' '.join(args_list)}", ".", {"prefix": "."},
            "tok.look.1", "c1", "111222333", "Tester", None, lambda *a, **k: None,
        )
        combined = "\n".join(lns) + "\n" + txt
        assert expect_sub in combined, f"{cmd} output missing {expect_sub}: {combined}"
        assert all(ord(c) < 128 for c in combined)
