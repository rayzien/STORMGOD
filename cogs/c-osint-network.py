"""
cogs/c-osint-network.py — OSINT Domain, IP & Network Intelligence cog.
Commands: .dns, .whois (.iplookup, .domain), .crt, .headers, .asn, .redirect
"""

import ipaddress
import re
import socket
from urllib.parse import quote

import requests

import awake_engine
from cogs._shared import DEFAULT_UA, ascii_clean, clamp_text, safe_public_get, trace_public_redirects
from utils import read_config

COG = {
    "name": "c-osint-network",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "osint",
    "description": "Domain DNS & RDAP/WHOIS, SSL certificate transparency (crt), HTTP header/tech stack detector, ASN & BGP lookup, URL redirect tracer.",
    "enabled": True,
}


def _cfg_timeout() -> int:
    try:
        return max(3, min(30, int(read_config().get("osint_http_timeout") or 10)))
    except Exception:
        return 10


def _osint_ua() -> str:
    return str(read_config().get("osint_user_agent") or DEFAULT_UA).strip() or DEFAULT_UA


def _json_get(url: str, headers=None, params=None, timeout: int = 8):
    hdr = {"User-Agent": _osint_ua()}
    if isinstance(headers, dict):
        hdr.update(headers)
    try:
        r = requests.get(url, headers=hdr, params=params, timeout=timeout)
        if r.status_code >= 400:
            return False, f"HTTP {r.status_code}"
        return True, r.json()
    except Exception as e:
        return False, str(e)


def _normalize_target_host(raw: str) -> str:
    s = str(raw or "").strip()
    if s.startswith(("http://", "https://")):
        s = re.sub(r"^https?://", "", s).split("/", 1)[0]
    s = s.split("?", 1)[0].split("#", 1)[0]
    if ":" in s and not re.fullmatch(r"\[?[0-9a-fA-F:]+\]?", s):
        s = s.split(":", 1)[0]
    return s.strip("[] ").lower()


def _is_public_ip_literal(host: str):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"):
        return False
    return True


def _resolve_public_ip(host: str):
    ip_chk = _is_public_ip_literal(host)
    if ip_chk is False:
        return None, f"Blocked private/reserved IP target: {host}"
    if ip_chk is True:
        return host, ""
    if not awake_engine.is_safe_public_url(f"https://{host}/"):
        return None, f"Blocked unsafe or private host: {host}"
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        for info in infos:
            addr = info[4][0].split("%", 1)[0]
            if _is_public_ip_literal(addr):
                return addr, ""
    except Exception as e:
        return None, f"DNS resolution failed: {e}"
    return None, f"Blocked unsafe resolved IP for {host}"


def handle_dns(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}dns <domain> [A|AAAA|MX|TXT|NS|ALL]"
        return [usage], "DNS LOOKUP", usage
    domain = _normalize_target_host(ctx.args[1])
    if not domain or "." not in domain:
        return ["Invalid domain name."], "DNS LOOKUP", "Provide a valid domain name."
    req_t = (ctx.args[2].upper() if len(ctx.args) > 2 else "ALL")
    rtypes = ["A", "AAAA", "MX", "TXT", "NS"] if req_t == "ALL" else [req_t]

    tmo = _cfg_timeout()
    lines = [f"DNS Records for {domain}:"]
    for rt in rtypes:
        ok, j = _json_get("https://cloudflare-dns.com/dns-query", headers={"Accept": "application/dns-json"}, params={"name": domain, "type": rt}, timeout=tmo)
        ans = (j.get("Answer") if ok and isinstance(j, dict) else None) or []
        vals = [clamp_text(a.get("data", ""), 80) for a in ans[:4] if isinstance(a, dict)]
        lines.append(f"  {rt:<4}: " + (", ".join(vals) if vals else "(none)"))
    return lines, f"DNS: {domain.upper()[:28]}", "\n".join(lines)


def _whois_ip(ip_addr: str, tmo: int):
    ip_chk = _is_public_ip_literal(ip_addr)
    if ip_chk is False:
        return [f"Blocked private/reserved IP: {ip_addr}"], "IP / WHOIS BLOCKED", f"Blocked unsafe/private IP `{ip_addr}`."

    ok, j = _json_get(f"https://ipwho.is/{quote(ip_addr)}", timeout=tmo)
    if ok and isinstance(j, dict) and j.get("success", True):
        conn = j.get("connection") or {}
        tz = j.get("timezone") or {}
        lines = [
            f"IP      : {j.get('ip', ip_addr)} ({j.get('type', 'IPv4')})",
            f"Geo     : {ascii_clean(j.get('city', ''))}, {ascii_clean(j.get('region', ''))}, {ascii_clean(j.get('country', ''))}",
            f"ASN/ISP : AS{conn.get('asn', '?')} | {ascii_clean(conn.get('isp') or conn.get('org') or 'N/A')}",
            f"TZ      : {ascii_clean(tz.get('id', 'N/A'))}",
        ]
        return lines, f"IP LOOKUP: {ip_addr}", "\n".join(lines)

    ok_r, rdap = _json_get(f"https://rdap.org/ip/{quote(ip_addr)}", headers={"Accept": "application/rdap+json, application/json"}, timeout=tmo)
    if ok_r and isinstance(rdap, dict):
        lines = [
            f"IP     : {ip_addr}",
            f"Name   : {ascii_clean(rdap.get('name', 'N/A'))} | Handle: {rdap.get('handle', 'N/A')}",
            f"CIDR   : {rdap.get('startAddress', '')} - {rdap.get('endAddress', '')}",
        ]
        return lines, f"RDAP IP: {ip_addr}", "\n".join(lines)
    return [f"IP WHOIS lookup failed for {ip_addr}: {j}"], "IP LOOKUP", f"Lookup failed for `{ip_addr}`."


def _extract_rdap_registrar(rdap: dict) -> str:
    for ent in (rdap.get("entities") or []):
        if "registrar" in (ent.get("roles") or []):
            vc = ent.get("vcardArray") or []
            if len(vc) >= 2 and isinstance(vc[1], list):
                for item in vc[1]:
                    if isinstance(item, list) and len(item) >= 4 and item[0] == "fn":
                        return ascii_clean(str(item[3]))
    return "N/A"


def handle_whois(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}whois <domain_or_ip>"
        return [usage], "WHOIS / IP LOOKUP", usage
    target = _normalize_target_host(ctx.args[1])
    tmo = _cfg_timeout()
    if _is_public_ip_literal(target) is not None:
        return _whois_ip(target, tmo)

    if not target or "." not in target:
        return ["Invalid domain or IP target."], "WHOIS LOOKUP", "Provide a valid public domain or IP."
    ok_r, rdap = _json_get(f"https://rdap.org/domain/{quote(target)}", headers={"Accept": "application/rdap+json, application/json"}, timeout=tmo)
    if not ok_r or not isinstance(rdap, dict):
        return [f"WHOIS/RDAP unavailable for {target} ({rdap})."], "WHOIS LOOKUP", f"RDAP failed for `{target}` ({rdap})."

    reg = _extract_rdap_registrar(rdap)
    dates = {ev.get("eventAction"): str(ev.get("eventDate") or "")[:10] for ev in (rdap.get("events") or []) if isinstance(ev, dict)}
    nss = [ascii_clean(ns.get("ldhName")) for ns in (rdap.get("nameservers") or [])[:4] if isinstance(ns, dict)]
    lines = [
        f"Domain    : {ascii_clean(rdap.get('ldhName', target))}",
        f"Registrar : {reg}",
        f"Created   : {dates.get('registration', 'N/A')} | Expires: {dates.get('expiration', 'N/A')}",
        f"Namesrv   : {', '.join(nss) or 'N/A'}",
        f"Status    : {', '.join(rdap.get('status') or [])[:90] or 'N/A'}",
    ]
    return lines, f"WHOIS: {target.upper()[:28]}", "\n".join(lines)


def handle_crt(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}crt <domain>"
        return [usage], "SSL CT SUBDOMAINS", usage
    domain = _normalize_target_host(ctx.args[1])
    if not domain or "." not in domain:
        return ["Invalid domain name."], "SSL CT", "Provide a valid domain name."
    tmo = _cfg_timeout()

    subdomains = set()
    ok, data = _json_get(f"https://api.certspotter.com/v1/issuances?domain={quote(domain)}&include_subdomains=true&expand=dns_names", timeout=tmo)
    if ok and isinstance(data, list):
        for entry in data:
            for dname in (entry.get("dns_names") or []):
                subdomains.add(str(dname).lower().strip())
    if not subdomains:
        ok2, data2 = _json_get(f"https://crt.sh/?q={quote('%.' + domain)}&output=json", timeout=tmo)
        if ok2 and isinstance(data2, list):
            for entry in data2[:200]:
                for dname in str(entry.get("name_value") or "").splitlines():
                    subdomains.add(dname.lower().strip())

    if not subdomains:
        return [f"No CT logs retrieved for {domain}."], "SSL CT LOGS", f"No CT subdomains returned for `{domain}`."
    sorted_subs = sorted(subdomains)
    lines = [f"CT Subdomains for {domain} ({len(sorted_subs)} unique):"]
    lines.extend(f"  - {s}" for s in sorted_subs[:22])
    return lines, f"SSL CT: {domain.upper()[:28]}", "\n".join(lines[:16])


def handle_headers(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}headers <https://url>"
        return [usage], "HTTP TECH & HEADERS", usage
    raw_url = ctx.args[1].strip()
    if not raw_url.startswith(("http://", "https://")):
        raw_url = f"https://{raw_url}"
    ok, meta, body = safe_public_get(raw_url, timeout=_cfg_timeout(), max_bytes=200_000)
    if not ok:
        return [f"Blocked or failed: {meta}"], "HTTP HEADERS", str(meta)

    hdrs = {str(k).lower(): str(v) for k, v in ((meta.get("headers") or {}) if isinstance(meta, dict) else {}).items()}
    techs = []
    if hdrs.get("server"):
        srv_v = hdrs["server"]
        techs.append("Cloudflare CDN" if "cloudflare" in srv_v.lower() else srv_v)
    if hdrs.get("cf-ray") and "Cloudflare CDN" not in techs:
        techs.append("Cloudflare CDN")
    if hdrs.get("x-powered-by"):
        techs.append(hdrs["x-powered-by"])
    if "__NEXT_DATA__" in body or "/_next/" in body:
        techs.append("Next.js")
    if "wp-content" in body:
        techs.append("WordPress")
    if "x-render-origin-server" in hdrs or "render" in hdrs.get("server", "").lower():
        techs.append("Render")
    if "x-vercel-id" in hdrs:
        techs.append("Vercel")

    lines = [
        f"URL    : {meta.get('url', raw_url)} (HTTP {meta.get('status')})",
        f"Stack  : {', '.join(dict.fromkeys(techs)) or 'Unknown'}",
        f"Server : {hdrs.get('server', 'hidden')} | Powered: {hdrs.get('x-powered-by', 'none')}",
        f"SecHdr : HSTS={'yes' if 'strict-transport-security' in hdrs else 'no'} | CSP={'yes' if 'content-security-policy' in hdrs else 'no'}",
    ]
    return lines, "HTTP HEADERS & STACK", "\n".join(lines)


def handle_asn(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}asn <ip_or_domain>"
        return [usage], "ASN & BGP LOOKUP", usage
    host = _normalize_target_host(ctx.args[1])
    ip_addr, err = _resolve_public_ip(host)
    if not ip_addr:
        return [err or "Blocked target."], "ASN LOOKUP BLOCKED", err or "Blocked target."
    tmo = _cfg_timeout()
    ok, j = _json_get(f"https://ipwho.is/{quote(ip_addr)}", timeout=tmo)
    if not ok or not isinstance(j, dict) or not j.get("success", True):
        return [f"ASN lookup failed for {ip_addr}: {j}"], "ASN LOOKUP", f"ASN lookup failed for `{ip_addr}`."
    conn = j.get("connection") or {}
    lines = [
        f"Target  : {host} -> {ip_addr}",
        f"ASN     : AS{conn.get('asn', '?')}",
        f"Org/ISP : {ascii_clean(conn.get('org') or conn.get('isp') or 'N/A')}",
        f"Geo     : {ascii_clean(j.get('city', ''))}, {ascii_clean(j.get('country', ''))}",
    ]
    return lines, f"ASN: AS{conn.get('asn', '?')}", "\n".join(lines)


def handle_redirect(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}redirect <url>"
        return [usage], "REDIRECT TRACER", usage
    raw_url = ctx.args[1].strip()
    if not raw_url.startswith(("http://", "https://")):
        raw_url = f"https://{raw_url}"
    ok, final_or_err, hops = trace_public_redirects(raw_url, timeout=_cfg_timeout())
    if not ok:
        return [f"Blocked or trace error: {final_or_err}"], "REDIRECT TRACER", str(final_or_err)
    lines = [f"Final Destination: {final_or_err} ({len(hops)} hop(s))"]
    for h in hops:
        lines.append(f"  {h['hop']}. [{h['status']}] {h['url']}" + (f" -> {h['location']}" if h["location"] else ""))
    return lines, "URL REDIRECT TRACE", "\n".join(lines)


def setup(registry):
    registry.register_command("dns", handle_dns, aliases=["dig", "nslookup"], desc="Query A, AAAA, MX, TXT, NS DNS records via DoH.", usage=".dns <domain> [type]", category="osint")
    registry.register_command("whois", handle_whois, aliases=["iplookup", "domain", "rdap"], desc="RDAP domain WHOIS and public IP geolocation/WHOIS lookup.", usage=".whois <domain_or_ip>", category="osint")
    registry.register_command("crt", handle_crt, aliases=["crtsh", "subdomains"], desc="Discover SSL certificate transparency subdomains for a domain.", usage=".crt <domain>", category="osint")
    registry.register_command("headers", handle_headers, aliases=["techstack", "httpinfo"], desc="Inspect SSRF-checked website response headers, CDN, and stack.", usage=".headers <url>", category="osint")
    registry.register_command("asn", handle_asn, aliases=["bgp"], desc="Map an IP or domain to its ASN, ISP, organization, and geo.", usage=".asn <ip_or_domain>", category="osint")
    registry.register_command("redirect", handle_redirect, aliases=["traceurl", "unshorten"], desc="Safely trace HTTP redirect hops without executing page scripts.", usage=".redirect <url>", category="osint")
