"""
cogs/c-osint-identity.py — OSINT Cross-Platform Username & Identity Search cog.
Commands: .usercheck, .ghcommits, .gravatar, .steam
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import re
from urllib.parse import quote
import xml.etree.ElementTree as ET

import requests

from cogs._shared import DEFAULT_UA, ascii_clean, clamp_text
from utils import read_config

COG = {
    "name": "c-osint-identity",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "osint",
    "description": "Cross-platform username checker, GitHub public commit email extractor, Gravatar lookup, and SteamID converter/lookup.",
    "enabled": True,
}

_STEAM64_BASE = 76561197960265728

_PLATFORMS = [
    ("GitHub", "https://api.github.com/users/{u}"),
    ("Reddit", "https://www.reddit.com/user/{u}/about.json"),
    ("YouTube", "https://www.youtube.com/@{u}"),
    ("Steam", "https://steamcommunity.com/id/{u}"),
    ("PyPI", "https://pypi.org/user/{u}/"),
    ("GitLab", "https://gitlab.com/api/v4/users?username={u}"),
    ("HuggingFace", "https://huggingface.co/api/users/{u}/overview"),
    ("X/Twitter", "https://x.com/{u}"),
]


def _cfg_timeout() -> int:
    try:
        return max(3, min(25, int(read_config().get("osint_http_timeout") or 8)))
    except Exception:
        return 8


def _probe(url: str, expect_json: bool = False, timeout: int = 8):
    ua = str(read_config().get("osint_user_agent") or DEFAULT_UA).strip() or DEFAULT_UA
    try:
        r = requests.get(url, headers={"User-Agent": ua}, timeout=timeout, allow_redirects=True)
        j = {}
        if expect_json:
            try:
                j = r.json()
            except Exception:
                j = {}
        return r.status_code, j, r.text if not expect_json else ""
    except Exception:
        return 0, {}, ""


def handle_usercheck(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}usercheck <username>"
        return [usage], "USERNAME OSINT CHECK", usage
    handle = re.sub(r"[^A-Za-z0-9._\-]", "", ctx.args[1].lstrip("@"))
    if not handle:
        return ["Invalid username."], "USERNAME CHECK", "Provide an alphanumeric username."
    tmo = _cfg_timeout()

    results = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {}
        for pname, tpl in _PLATFORMS:
            url = tpl.format(u=quote(handle))
            is_json = pname in ("GitHub", "Reddit", "GitLab", "HuggingFace")
            futs[pool.submit(_probe, url, is_json, tmo)] = (pname, url)
        for fut in as_completed(futs):
            pname, url = futs[fut]
            code, j, txt = fut.result()
            status = "UNKNOWN"
            if code == 200:
                if pname == "GitLab" and isinstance(j, list) and not j:
                    status = "AVAILABLE"
                elif pname == "Steam" and "The specified profile could not be found" in txt:
                    status = "AVAILABLE"
                else:
                    status = "TAKEN"
            elif code == 404:
                status = "AVAILABLE"
            elif code in (403, 429):
                status = f"RATE_LIMIT ({code})"
            elif code:
                status = f"HTTP_{code}"
            results[pname] = (status, url)

    lines = [f"Handle: {handle}"]
    for pname, _ in _PLATFORMS:
        st, url = results.get(pname, ("ERROR", ""))
        lines.append(f"  {pname:<11}: {st}")
    return lines, f"USERCHECK: {handle.upper()[:28]}", "\n".join(lines)


def handle_ghcommits(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}ghcommits <github_username>"
        return [usage], "GITHUB COMMIT OSINT", usage
    user = re.sub(r"[^A-Za-z0-9\-]", "", ctx.args[1].lstrip("@"))
    if not user:
        return ["Invalid GitHub username."], "GITHUB COMMIT OSINT", "Invalid GitHub username."
    tmo = _cfg_timeout()

    emails = {}
    repos_seen = set()
    code, events, _ = _probe(f"https://api.github.com/users/{quote(user)}/events/public?per_page=30", expect_json=True, timeout=tmo)
    if code == 200 and isinstance(events, list):
        for ev in events:
            if not isinstance(ev, dict) or ev.get("type") != "PushEvent":
                continue
            rname = (ev.get("repo") or {}).get("name") or ""
            if rname:
                repos_seen.add(rname)
            for c in ((ev.get("payload") or {}).get("commits") or []):
                au = c.get("author") or {}
                em = str(au.get("email") or "").strip()
                nm = ascii_clean(au.get("name") or "")
                if em:
                    emails[em] = nm

    # Fallback check user's top non-fork repos if PushEvent commits hidden
    if not emails:
        rc, repos, _ = _probe(f"https://api.github.com/users/{quote(user)}/repos?sort=updated&per_page=3", expect_json=True, timeout=tmo)
        if rc == 200 and isinstance(repos, list):
            for rp in repos[:3]:
                full = rp.get("full_name")
                if not full:
                    continue
                repos_seen.add(full)
                cc, commits, _ = _probe(f"https://api.github.com/repos/{full}/commits?per_page=5", expect_json=True, timeout=tmo)
                if cc == 200 and isinstance(commits, list):
                    for cm in commits:
                        au = (cm.get("commit") or {}).get("author") or {}
                        em = str(au.get("email") or "").strip()
                        nm = ascii_clean(au.get("name") or "")
                        if em:
                            emails[em] = nm

    lines = [
        f"GitHub User : {user}",
        f"Public Repos: {', '.join(sorted(repos_seen)[:5]) or 'none scanned'}",
        f"Emails Found: {len(emails)}",
    ]
    for em, nm in list(emails.items())[:12]:
        lines.append(f"  - {em}" + (f" ({nm})" if nm else ""))
    if not emails:
        lines.append("  (No public commit emails found in recent activity)")
    return lines, f"GH COMMITS: {user.upper()[:26]}", "\n".join(lines)


def handle_gravatar(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}gravatar <email>"
        return [usage], "GRAVATAR LOOKUP", usage
    email = ctx.args[1].strip().lower()
    if "@" not in email:
        return ["Provide a valid email address."], "GRAVATAR LOOKUP", "Provide a valid email address."
    md5_h = hashlib.md5(email.encode("utf-8")).hexdigest()
    sha256_h = hashlib.sha256(email.encode("utf-8")).hexdigest()
    tmo = _cfg_timeout()

    av_code, _, _ = _probe(f"https://www.gravatar.com/avatar/{md5_h}?d=404", expect_json=False, timeout=tmo)
    prof_code, prof_j, _ = _probe(f"https://en.gravatar.com/{md5_h}.json", expect_json=True, timeout=tmo)

    lines = [
        f"MD5    : {md5_h}",
        f"SHA256 : {sha256_h[:32]}...",
        f"Avatar : {'EXISTS (https://www.gravatar.com/avatar/' + md5_h + ')' if av_code == 200 else f'Not found (HTTP {av_code})'}",
    ]
    entry = ((prof_j.get("entry") or [None])[0]) if prof_code == 200 and isinstance(prof_j, dict) else None
    if isinstance(entry, dict):
        lines.append(f"Profile: {ascii_clean(entry.get('displayName') or entry.get('preferredUsername'))} | {entry.get('profileUrl', '')}")
        if entry.get("aboutMe"):
            lines.append(f"Bio    : {clamp_text(entry['aboutMe'], 100)}")
    return lines, "GRAVATAR OSINT", "\n".join(lines)


def _convert_steam_id(raw: str) -> dict:
    s = str(raw or "").strip()
    steam64 = None
    if re.fullmatch(r"7656\d{13}", s):
        steam64 = int(s)
    elif re.fullmatch(r"STEAM_[01]:([01]):(\d+)", s, re.I):
        m = re.fullmatch(r"STEAM_[01]:([01]):(\d+)", s, re.I)
        y, z = int(m.group(1)), int(m.group(2))
        steam64 = _STEAM64_BASE + (z * 2) + y
    elif re.fullmatch(r"\[?U:1:(\d+)\]?", s, re.I):
        m = re.fullmatch(r"\[?U:1:(\d+)\]?", s, re.I)
        steam64 = _STEAM64_BASE + int(m.group(1))
    if steam64 is None:
        return {}
    acct = steam64 - _STEAM64_BASE
    y = acct % 2
    z = acct // 2
    return {
        "steam64": steam64,
        "steam2": f"STEAM_0:{y}:{z}",
        "steam3": f"[U:1:{acct}]",
    }


def handle_steam(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}steam <steamid64 | STEAM_0:x:y | [U:1:x] | custom_url>"
        return [usage], "STEAM OSINT", usage
    raw = ctx.args[1].strip().rstrip("/").split("/")[-1]
    conv = _convert_steam_id(raw)
    tmo = _cfg_timeout()

    if conv:
        xml_url = f"https://steamcommunity.com/profiles/{conv['steam64']}/?xml=1"
    else:
        xml_url = f"https://steamcommunity.com/id/{quote(raw)}/?xml=1"
    code, _, xml_txt = _probe(xml_url, expect_json=False, timeout=tmo)

    lines = []
    if conv:
        lines.extend([
            f"SteamID64 : {conv['steam64']}",
            f"SteamID   : {conv['steam2']}",
            f"SteamID3  : {conv['steam3']}",
        ])
    if code == 200 and xml_txt and "<steamID64>" in xml_txt:
        try:
            root = ET.fromstring(xml_txt)
            s64 = (root.findtext("steamID64") or "").strip()
            if not conv and s64:
                conv = _convert_steam_id(s64)
                if conv:
                    lines.extend([
                        f"SteamID64 : {conv['steam64']}",
                        f"SteamID   : {conv['steam2']}",
                        f"SteamID3  : {conv['steam3']}",
                    ])
            lines.extend([
                f"Name      : {ascii_clean(root.findtext('steamID') or raw)}",
                f"VAC Ban   : {'YES' if (root.findtext('vacBanned') or '0') == '1' else 'Clean'} | Trade: {ascii_clean(root.findtext('tradeBanState') or 'None')}",
                f"Created   : {ascii_clean(root.findtext('memberSince') or 'Private/Hidden')}",
            ])
        except Exception:
            pass
    if not lines:
        return [f"Steam profile '{ascii_clean(raw)}' not resolved (HTTP {code})."], "STEAM OSINT", f"Steam profile `{ascii_clean(raw)}` unavailable (HTTP {code})."
    return lines, "STEAM OSINT & CONVERTER", "\n".join(lines)


def setup(registry):
    registry.register_command("usercheck", handle_usercheck, aliases=["sherlock", "handlecheck"], desc="Check username existence across major public platforms.", usage=".usercheck <handle>", category="osint")
    registry.register_command("ghcommits", handle_ghcommits, aliases=["gitemails"], desc="Extract author emails from a user's recent public GitHub commits.", usage=".ghcommits <github_user>", category="osint")
    registry.register_command("gravatar", handle_gravatar, aliases=["grav"], desc="Hash an email and look up public Gravatar avatar & profile.", usage=".gravatar <email>", category="osint")
    registry.register_command("steam", handle_steam, aliases=["steamid"], desc="Convert SteamID formats and inspect public VAC/trade ban & join date.", usage=".steam <id_or_custom_url>", category="osint")
