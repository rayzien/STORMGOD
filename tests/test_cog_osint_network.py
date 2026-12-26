import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import cog_manager
import commands
import supabase_db
import utils


def test_c_osint_network_ssrf_guards_and_dns_rdap_crt_redirect(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_db, "is_enabled", lambda: False)
    (tmp_path / "config.txt").write_text(
        "token=tok.net.1\nlistener_id=self\naccess_mode=public\nprefix=.\nosint_http_timeout=8\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils, "get_self_id", lambda tok: "111222333")

    mgr = cog_manager.CogManager(cogs_dir=os.path.join(ROOT_DIR, "cogs"))
    mgr._bootstrapped = True
    ok, msg = mgr.load_cog("c-osint-network")
    assert ok, msg
    monkeypatch.setattr(cog_manager, "_MANAGER", mgr)
    monkeypatch.setattr(commands, "get_cog_manager", lambda: mgr)

    cog_mod = sys.modules["stormgod_cog_c-osint-network"]

    # SSRF rejection on local/private/CGNAT targets for .headers, .redirect, .asn
    for cmd, args in [
        ("headers", ["headers", "http://127.0.0.1:8080/"]),
        ("redirect", ["redirect", "http://100.64.0.5/secret"]),
        ("asn", ["asn", "10.0.0.1"]),
        ("whois", ["whois", "169.254.169.254"]),
    ]:
        lns, ttl, txt = commands.dispatch_command(
            cmd, args, f".{' '.join(args)}", ".", {"prefix": "."}, "tok.net.1",
            "c1", "111222333", "Owner", None, lambda *a, **k: None,
        )
        combined = ("\n".join(lns) + "\n" + txt).lower()
        assert "blocked" in combined or "private" in combined or "unsafe" in combined

    # Real response parsing across DoH, RDAP, CertSpotter, ipwho.is, headers & redirect tracer
    def fake_json_get(url, headers=None, params=None, timeout=8):
        if "cloudflare-dns.com" in url:
            rt = (params or {}).get("type", "A")
            return True, {"Answer": [{"data": f"93.184.216.34 ({rt})"}]}
        if "rdap.org/domain/" in url:
            return True, {
                "ldhName": "EXAMPLE.COM",
                "status": ["client delete prohibited"],
                "entities": [{"roles": ["registrar"], "vcardArray": ["vcard", [["fn", {}, "text", "Example Registrar LLC"]]]}],
                "events": [{"eventAction": "registration", "eventDate": "1995-08-14T04:00:00Z"}],
                "nameservers": [{"ldhName": "a.iana-servers.net"}],
            }
        if "ipwho.is/" in url:
            return True, {
                "ip": "8.8.8.8", "success": True, "country": "United States", "city": "Mountain View",
                "connection": {"asn": 15169, "org": "Google LLC", "isp": "Google LLC"},
            }
        if "certspotter.com" in url:
            return True, [{"dns_names": ["example.org", "www.example.org", "api.example.org"]}]
        return False, "unmocked"

    monkeypatch.setattr(cog_mod, "_json_get", fake_json_get)
    monkeypatch.setattr(
        cog_mod,
        "safe_public_get",
        lambda u, **kw: (True, {"url": "https://example.org", "status": 200, "headers": {"Server": "cloudflare", "CF-Ray": "abc-SJC", "X-Powered-By": "Next.js"}}, "<html>__NEXT_DATA__</html>"),
    )
    monkeypatch.setattr(
        cog_mod,
        "trace_public_redirects",
        lambda u, **kw: (True, "https://example.org/final", [{"hop": 1, "url": u, "status": 301, "location": "https://example.org/final"}, {"hop": 2, "url": "https://example.org/final", "status": 200, "location": ""}]),
    )

    ldns, _, _ = commands.dispatch_command("dns", ["dns", "example.com"], ".dns example.com", ".", {"prefix": "."}, "tok.net.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "93.184.216.34" in "\n".join(ldns)

    lw, _, _ = commands.dispatch_command("whois", ["whois", "example.com"], ".whois example.com", ".", {"prefix": "."}, "tok.net.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "Example Registrar LLC" in "\n".join(lw)

    lcrt, _, _ = commands.dispatch_command("crt", ["crt", "example.org"], ".crt example.org", ".", {"prefix": "."}, "tok.net.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "api.example.org" in "\n".join(lcrt)

    lhdr, _, _ = commands.dispatch_command("headers", ["headers", "https://example.org"], ".headers https://example.org", ".", {"prefix": "."}, "tok.net.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "Cloudflare" in "\n".join(lhdr) and "Next.js" in "\n".join(lhdr)

    lasn, _, _ = commands.dispatch_command("asn", ["asn", "8.8.8.8"], ".asn 8.8.8.8", ".", {"prefix": "."}, "tok.net.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "AS15169" in "\n".join(lasn)

    lred, _, tred = commands.dispatch_command("redirect", ["redirect", "https://short.test/x"], ".redirect https://short.test/x", ".", {"prefix": "."}, "tok.net.1", "c1", "111222333", "Owner", None, lambda *a, **k: None)
    assert "https://example.org/final" in "\n".join(lred)
