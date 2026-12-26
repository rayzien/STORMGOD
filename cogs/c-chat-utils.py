"""
cogs/c-chat-utils.py — Chat & Message Utilities cog for STORM GOD.
Commands: .firstmsg, .ghostping, .typing, .exportchat, .translate, .transcribe, .srvbackup, .mutuals
Hooks: on_message, on_message_delete
"""

from collections import deque
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time

import requests

import awake_engine
from cogs._shared import DEFAULT_UA, ascii_clean, clamp_text, confine_path, safe_public_get, utc_now_str
from utils import BASE_DIR, discord_api_headers, discord_http_request, extract_guilds_from_session, get_registered_discord_bot, get_self_id, read_config, safe_session_user, send_text_to_discord, write_config

COG = {
    "name": "c-chat-utils",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "First-message finder, ghost ping detector, typing spoof/hide, chat exporter, translator, voice transcriber, server backup, mutuals.",
    "enabled": True,
}

EXPORTS_DIR = os.path.join(BASE_DIR, "exports")

_LOCK = threading.RLock()
_MSG_PING_CACHE = {}  # msg_id -> {author_id, author_name, channel_id, guild_id, content, mentions, time}
_GHOST_PINGS = deque(maxlen=40)
_TYPING_THREADS = {}  # (token_prefix, channel_id) -> threading.Event
_AUTO_TRANSLATE_COOLDOWN = {}


def _discord_req(method: str, token: str, path: str, params=None, body=None, bot=None):
    if not token or token == "YOUR_TOKEN_HERE":
        return 401, {"message": "No Discord token configured"}
    try:
        url = f"https://discord.com/api/v10{path}"
        r = discord_http_request(
            method.upper(),
            url,
            token,
            content_type=("application/json" if body is not None else None),
            bot=bot,
            params=params,
            json=body,
            respect_cooldown=True,
            max_wait=4.0,
            timeout=10,
        )
        if r.status_code == 204 or not (getattr(r, "text", "") or "").strip():
            return r.status_code, {}
        data = r.json() if "json" in (r.headers.get("Content-Type") or "").lower() else {}
        return r.status_code, data
    except Exception as e:
        return 0, {"message": str(e)}


def _translate_mymemory(text: str, target_lang: str = "en"):
    clean = str(text or "").strip()
    tgt = re.sub(r"[^a-zA-Z\-]", "", str(target_lang or "en"))[:8] or "en"
    try:
        r = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": clean[:450], "langpair": f"Autodetect|{tgt}"},
            headers={"User-Agent": DEFAULT_UA},
            timeout=8,
        )
        if r.status_code != 200:
            return False, f"HTTP {r.status_code}", "", ""
        j = r.json()
        if int(j.get("responseStatus") or 0) != 200:
            return False, str((j.get("responseData") or {}).get("translatedText") or "Translate failed"), "", ""
        rd = j.get("responseData") or {}
        return True, "", str(rd.get("translatedText") or ""), str(rd.get("detectedLanguage") or "auto")
    except Exception as e:
        return False, str(e), "", ""


def handle_firstmsg(ctx):
    cid = str(ctx.channel_id or "")
    if len(ctx.args) > 1 and re.fullmatch(r"\d{15,22}", ctx.args[1]):
        cid = ctx.args[1]
    if not cid.isdigit():
        return [f"Usage: {ctx.prefix}firstmsg [channel_id]"], "FIRST MESSAGE", f"Usage: `{ctx.prefix}firstmsg [channel_id]`"

    code, data = _discord_req("GET", ctx.token, f"/channels/{cid}/messages", params={"after": "0", "limit": "1"}, bot=ctx.bot)
    if code != 200 or not isinstance(data, list) or not data:
        return [f"Could not fetch first message (HTTP {code})."], "FIRST MESSAGE", f"Failed to fetch first message (HTTP {code})."
    msg = data[0]
    mid = str(msg.get("id") or "")
    author = ascii_clean(((msg.get("author") or {}).get("username") or "Unknown"))
    ts = str(msg.get("timestamp") or "")[:19].replace("T", " ")
    gid_seg = str(ctx.guild_id or "@me")
    link = f"https://discord.com/channels/{gid_seg}/{cid}/{mid}"
    snippet = clamp_text(msg.get("content") or "[attachment/embed]", 90)
    lines = [
        f"Author  : {author}",
        f"Sent At : {ts}",
        f"Snippet : {snippet}",
        f"Link    : {link}",
    ]
    return lines, "FIRST MESSAGE", link


def handle_ghostping(ctx):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "list"
    with _LOCK:
        if sub == "clear":
            _GHOST_PINGS.clear()
            return ["Ghost ping log cleared."], "GHOST PINGS", "Cleared ghost ping log."
        items = list(_GHOST_PINGS)
    if not items:
        return ["No ghost pings captured in this session yet."], "GHOST PINGS", "No ghost pings recorded yet."
    lines = [f"[{it['time']}] #{it['channel_id']} {ascii_clean(it['author_name'])}: {clamp_text(it['content'], 60)}" for it in list(reversed(items))[:10]]
    return lines, f"GHOST PINGS ({len(items)})", "\n".join(lines[:5])


def handle_typing(ctx):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "status"
    cid = str(ctx.channel_id or "")
    tok_hash = hashlib.sha256(str(ctx.token or "").encode("utf-8")).hexdigest()[:12]
    key = (tok_hash, cid)

    if sub in ("hide", "cloak") and len(ctx.args) > 2:
        val = "true" if ctx.args[2].lower() in ("on", "true", "1", "yes") else "false"
        write_config({"typing_hide_all": val})
        if val == "true":
            with _LOCK:
                for ev in _TYPING_THREADS.values():
                    ev.set()
                _TYPING_THREADS.clear()
        return [f"Typing Indicator Hide: {val.upper()}"], "TYPING CONTROL", f"Typing spoof & indicator hide set to `{val.upper()}`."

    if sub == "status":
        hide_on = str(read_config().get("typing_hide_all") or "false").lower() == "true"
        with _LOCK:
            spoof_count = len(_TYPING_THREADS)
        lines = [f"Active Spoofers : {spoof_count}", f"Hide Outgoing   : {'ON' if hide_on else 'OFF'}"]
        return lines, "TYPING STATUS", f"Active typing spoofers: `{spoof_count}` | Hide outgoing: `{'ON' if hide_on else 'OFF'}`"

    if sub in ("off", "stop"):
        stop_all = len(ctx.args) > 2 and ctx.args[2].lower() == "all"
        with _LOCK:
            if stop_all:
                cnt = len(_TYPING_THREADS)
                for e in _TYPING_THREADS.values():
                    e.set()
                _TYPING_THREADS.clear()
                ev = None
            else:
                cnt = 0
                ev = _TYPING_THREADS.pop(key, None)
        if stop_all:
            if cnt:
                return [f"Stopped all {cnt} active typing spoofer(s)."], "TYPING SPOOF", f"Stopped all `{cnt}` active typing spoofer(s)."
            return ["No active typing spoofers running."], "TYPING SPOOF", "No active typing spoofers running."
        if ev:
            ev.set()
            return [f"Stopped continuous typing in #{cid}."], "TYPING SPOOF", f"Stopped typing spoof in `<#{cid}>`."
        return [f"No active typing spoofer in #{cid}."], "TYPING SPOOF", "No active typing spoofer in this channel."

    if sub in ("on", "start", "spoof"):
        if str(read_config().get("typing_hide_all") or "false").lower() == "true":
            return ["Typing Hide Mode is ON.", f"Run {ctx.prefix}typing hide off first."], "TYPING HIDDEN", "Typing Hide Mode is active; turn it off first."
        with _LOCK:
            old = _TYPING_THREADS.pop(key, None)
            if old:
                old.set()
            stop_ev = threading.Event()
            _TYPING_THREADS[key] = stop_ev

        def _typing_loop():
            deadline = time.monotonic() + 1800.0
            err_streak = 0
            while not stop_ev.is_set() and time.monotonic() < deadline:
                code, _ = _discord_req("POST", ctx.token, f"/channels/{cid}/typing", bot=ctx.bot)
                if code in (401, 403, 404):
                    break
                if code in (0, 429) or code >= 500:
                    err_streak += 1
                    if err_streak >= 3:
                        break
                    wait_s = 12.0 if code == 429 else 10.0
                else:
                    err_streak = 0
                    wait_s = 8.5
                stop_ev.wait(wait_s)
            with _LOCK:
                if _TYPING_THREADS.get(key) is stop_ev:
                    _TYPING_THREADS.pop(key, None)

        threading.Thread(target=_typing_loop, name=f"sg-typing-{cid}", daemon=True).start()
        return [f"Continuous typing spoof ACTIVE in #{cid}.", f"Stop with: {ctx.prefix}typing off"], "TYPING SPOOF", f"Continuous typing active in `<#{cid}>`."

    usage = f"Usage: {ctx.prefix}typing <on|off [all]|hide <on|off>|status>"
    return [usage], "TYPING CONTROL", usage


def handle_exportchat(ctx):
    cid = str(ctx.channel_id or "")
    count = 50
    fmt = "txt"
    for a in ctx.args[1:]:
        al = a.lower().strip()
        if al in ("txt", "json"):
            fmt = al
        elif a.isdigit():
            count = max(1, min(500, int(a)))

    collected = []
    before_id = None
    deadline = time.monotonic() + 25.0
    while len(collected) < count and time.monotonic() < deadline:
        batch = min(100, count - len(collected))
        params = {"limit": str(batch)}
        if before_id:
            params["before"] = before_id
        code, data = _discord_req("GET", ctx.token, f"/channels/{cid}/messages", params=params, bot=ctx.bot)
        if code in (401, 403, 429):
            break
        if code != 200 or not isinstance(data, list) or not data:
            break
        collected.extend(data)
        before_id = str(data[-1].get("id") or "")
        if len(data) < batch or not before_id:
            break
        if len(collected) < count and time.monotonic() + 0.4 < deadline:
            time.sleep(0.4)

    if not collected:
        return [f"No messages exported from #{cid}."], "CHAT EXPORTER", f"Could not export messages from `<#{cid}>`."

    collected.reverse()  # chronological oldest -> newest
    os.makedirs(EXPORTS_DIR, exist_ok=True)
    fname = f"chat_{cid}_{int(time.time())}.{fmt}"
    out_path = confine_path(EXPORTS_DIR, fname)

    if fmt == "json":
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(collected, f, indent=2, ensure_ascii=True)
    else:
        with open(out_path, "w", encoding="utf-8") as f:
            for m in collected:
                au = ascii_clean(((m.get("author") or {}).get("username") or "Unknown"))
                ts = str(m.get("timestamp") or "")[:19]
                txt = ascii_clean(m.get("content") or "")
                f.write(f"[{ts}] {au}: {txt}\n")

    lines = [
        f"Exported : {len(collected)} message(s)",
        f"Format   : {fmt.upper()}",
        f"Saved To : exports/{fname}",
    ]
    return lines, "CHAT EXPORTED", f"Exported `{len(collected)}` messages to `exports/{fname}`."


def handle_translate(ctx):
    cfg = read_config()
    default_tgt = str(cfg.get("translate_target_lang") or "en").strip() or "en"
    if len(ctx.args) >= 2 and ctx.args[1].lower() == "auto":
        mode = ctx.args[2].lower() if len(ctx.args) > 2 else "status"
        ch_id = ctx.args[3] if len(ctx.args) > 3 and ctx.args[3].isdigit() else str(ctx.channel_id or "")
        cur_raw = str(cfg.get("translate_auto_channels") or "")
        chans = {c.strip() for c in cur_raw.split(",") if c.strip()}
        if mode == "on" and ch_id:
            chans.add(ch_id)
            write_config({"translate_auto_channels": ",".join(sorted(chans))})
            return [f"Auto-translate ON for #{ch_id} (-> {default_tgt})"], "TRANSLATOR", f"Auto-translate enabled for `<#{ch_id}>` -> `{default_tgt}`."
        if mode == "off" and ch_id:
            chans.discard(ch_id)
            write_config({"translate_auto_channels": ",".join(sorted(chans))})
            return [f"Auto-translate OFF for #{ch_id}"], "TRANSLATOR", f"Auto-translate disabled for `<#{ch_id}>`."
        return [f"Auto-translate channels: {', '.join(sorted(chans)) or 'none'}"], "TRANSLATOR", f"Auto-translate channels: `{', '.join(sorted(chans)) or 'none'}`"

    # Check if first arg is a 2-5 letter lang code followed by text (e.g. `.translate en hola`)
    args = ctx.args[1:]
    target = default_tgt
    if len(args) >= 2 and re.fullmatch(r"[a-zA-Z]{2}(?:-[a-zA-Z]{2})?", args[0]):
        target = args[0].lower()
        body = " ".join(args[1:]).strip()
    else:
        body = " ".join(args).strip()

    if not body:
        ref = (ctx.message or {}).get("referenced_message") or {}
        body = str(ref.get("content") or "").strip()
    if not body:
        usage = f"Usage: {ctx.prefix}translate [lang] <text> | auto <on|off>"
        return [usage], "TRANSLATOR", usage

    ok, err, translated, detected = _translate_mymemory(body, target_lang=target)
    if not ok:
        return [f"Translate failed: {err}"], "TRANSLATOR", f"Translation error: `{err}`"
    lines = [
        f"Detected   : {detected}",
        f"Target     : {target}",
        f"Translated : {clamp_text(translated, 180)}",
    ]
    return lines, f"TRANSLATE ({detected} -> {target})", clamp_text(translated, 1500)


def _transcribe_audio_bytes(audio_bytes: bytes, ext: str = ".ogg"):
    cfg = read_config()
    stt_url = str(cfg.get("stt_api_url") or "https://api-inference.huggingface.co/models/openai/whisper-large-v3-turbo").strip()
    stt_key = str(cfg.get("stt_api_key") or cfg.get("huggingface_token") or "").strip()

    if stt_key and stt_url:
        if not awake_engine.is_safe_public_url(stt_url, resolve_dns=True):
            return False, f"Blocked unsafe or private STT endpoint URL: {stt_url}"
        try:
            r = requests.post(
                stt_url,
                headers={"Authorization": f"Bearer {stt_key}", "User-Agent": DEFAULT_UA},
                data=audio_bytes,
                timeout=30,
                allow_redirects=False,
            )
            if r.status_code == 200:
                j = r.json()
                txt = j.get("text") if isinstance(j, dict) else (j[0].get("text") if isinstance(j, list) and j else "")
                if txt:
                    return True, str(txt).strip()
        except Exception:
            pass

    # Real local ffmpeg -> wav -> SpeechRecognition fallback if available
    try:
        import speech_recognition as sr
        with tempfile.TemporaryDirectory() as td:
            in_p = os.path.join(td, f"voice{ext}")
            wav_p = os.path.join(td, "voice.wav")
            with open(in_p, "wb") as f:
                f.write(audio_bytes)
            subprocess.run(["ffmpeg", "-y", "-i", in_p, "-ar", "16000", "-ac", "1", wav_p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=True)
            rec = sr.Recognizer()
            with sr.AudioFile(wav_p) as src:
                audio = rec.record(src)
            txt = rec.recognize_google(audio)
            return True, str(txt).strip()
    except Exception as e:
        return False, f"Configure HuggingFace / STT API key in Settings (fallback error: {e})"


def handle_transcribe(ctx):
    url = ""
    if len(ctx.args) > 1 and ctx.args[1].startswith(("http://", "https://")):
        url = ctx.args[1].strip()
    if not url:
        ref = (ctx.message or {}).get("referenced_message") or {}
        for att in (ref.get("attachments") or []):
            if att.get("url"):
                url = str(att["url"])
                break
    if not url:
        for att in ((ctx.message or {}).get("attachments") or []):
            if att.get("url"):
                url = str(att["url"])
                break
    if not url:
        usage = f"Reply to a voice message or run {ctx.prefix}transcribe <audio_url>"
        return [usage], "VOICE TRANSCRIBER", usage

    ok, meta_or_err, data_bytes = safe_public_get(url, max_bytes=8_000_000, as_bytes=True)
    if not ok or not data_bytes:
        return [f"Could not download audio: {meta_or_err}"], "VOICE TRANSCRIBER", f"Download failed: `{meta_or_err}`"
    ok_t, text_or_err = _transcribe_audio_bytes(data_bytes, ext=".ogg")
    if not ok_t:
        return [clamp_text(text_or_err, 120)], "VOICE TRANSCRIBER", text_or_err
    return [clamp_text(text_or_err, 220)], "TRANSCRIPTION", clamp_text(text_or_err, 1800)


def handle_srvbackup(ctx):
    reg_bot = getattr(ctx, "bot", None) or get_registered_discord_bot(ctx.token)
    gw_guilds = extract_guilds_from_session(getattr(getattr(reg_bot, "gateway", None), "session", None)) if reg_bot is not None else []
    if gw_guilds:
        code, guilds = 200, gw_guilds
    else:
        code, guilds = _discord_req("GET", ctx.token, "/users/@me/guilds", bot=getattr(ctx, "bot", None))
    if code != 200 or not isinstance(guilds, list):
        return [f"Failed to list guilds (HTTP {code})."], "SERVER BACKUP", f"Failed to fetch guild list (HTTP {code})."

    backup = []
    deadline = time.monotonic() + 25.0
    rest_probes = 0
    rest_aborted = False
    err_streak = 0
    for g in guilds:
        gid = str(g.get("id") or "")
        name = ascii_clean(g.get("name") or gid)
        vanity = g.get("vanity_url_code")
        inv_url = f"https://discord.gg/{vanity}" if vanity else ""
        if not inv_url and gid and not rest_aborted and rest_probes < 15 and time.monotonic() < deadline:
            if rest_probes > 0:
                time.sleep(0.55)
            ic, invs = _discord_req("GET", ctx.token, f"/guilds/{gid}/invites", bot=getattr(ctx, "bot", None))
            rest_probes += 1
            if ic in (401, 403, 429):
                rest_aborted = True
            elif ic == 0 or ic >= 500:
                err_streak += 1
                if err_streak >= 3:
                    rest_aborted = True
            else:
                err_streak = 0
                if ic == 200 and isinstance(invs, list) and invs:
                    inv_url = f"https://discord.gg/{invs[0].get('code')}"
        backup.append({"id": gid, "name": name, "invite": inv_url})

    os.makedirs(EXPORTS_DIR, exist_ok=True)
    out_path = confine_path(EXPORTS_DIR, "servers_backup.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"saved_at": utc_now_str(), "count": len(backup), "servers": backup}, f, indent=2, ensure_ascii=True)

    lines = [f"Backed Up : {len(backup)} server(s)", "Saved To  : exports/servers_backup.json"]
    lines.extend(f"- {b['name']} ({b['id']}) {b['invite'] or '[no invite perms]'}" for b in backup[:8])
    return lines, "SERVER BACKUP", f"Saved backup of `{len(backup)}` servers to `exports/servers_backup.json`."


def handle_mutuals(ctx):
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}mutuals <user_id>"
        return [usage], "MUTUAL FINDER", usage
    m = re.search(r"(\d{15,22})", ctx.args[1])
    if not m:
        return ["Invalid user ID."], "MUTUAL FINDER", "Provide a valid numeric user ID."
    uid = m.group(1)

    code_p, prof = _discord_req("GET", ctx.token, f"/users/{uid}/profile", params={"with_mutual_guilds": "true", "with_mutual_friends": "true"}, bot=ctx.bot)
    code_r, rels = _discord_req("GET", ctx.token, f"/users/{uid}/relationships", bot=ctx.bot)
    if code_p != 200 and code_r != 200:
        return [f"Could not inspect mutuals for {uid} (HTTP {code_p})."], "MUTUAL FINDER", f"Mutual lookup failed for `{uid}` (HTTP {code_p})."

    mguilds = (prof.get("mutual_guilds") if isinstance(prof, dict) else None) or []
    mfriends = []
    if isinstance(prof, dict) and isinstance(prof.get("mutual_friends"), list):
        mfriends = prof["mutual_friends"]
    elif code_r == 200 and isinstance(rels, list):
        mfriends = rels

    lines = [f"Target         : {uid}", f"Mutual Servers : {len(mguilds)}", f"Mutual Friends : {len(mfriends)}"]
    for g in mguilds[:8]:
        nick = f" (nick: {ascii_clean(g['nick'])})" if g.get("nick") else ""
        lines.append(f"  Server {g.get('id')}{nick}")
    for fr in mfriends[:8]:
        lines.append(f"  Friend {ascii_clean(fr.get('username') or fr.get('id'))} ({fr.get('id')})")
    return lines, f"MUTUALS: {uid}", "\n".join(lines[:10])


def _on_message(msg, bot, token):
    if not isinstance(msg, dict):
        return
    author = msg.get("author") or {}
    if author.get("bot") or msg.get("webhook_id"):
        return
    cid = str(msg.get("channel_id") or "")
    mid = str(msg.get("id") or "")
    content = str(msg.get("content") or "").strip()
    if not (cid and mid and content):
        return

    sess_uid = str((safe_session_user(getattr(bot, "gateway", None)) or {}).get("id") or "")
    self_uid = sess_uid or (get_self_id(token) or "")
    author_id = str(author.get("id") or "")
    author_name = str(author.get("global_name") or author.get("username") or "Unknown")

    # 1. Ghost ping cache
    mentioned_ids = {str(u.get("id") or "") for u in (msg.get("mentions") or []) if isinstance(u, dict)}
    is_self_mentioned = bool(self_uid and (self_uid in mentioned_ids or f"<@{self_uid}>" in content or f"<@!{self_uid}>" in content))
    if author_id != self_uid and (is_self_mentioned or "@everyone" in content or "@here" in content):
        with _LOCK:
            _MSG_PING_CACHE[mid] = {
                "author_id": author_id,
                "author_name": author_name,
                "channel_id": cid,
                "guild_id": str(msg.get("guild_id") or ""),
                "content": content,
                "time": utc_now_str(),
            }
            if len(_MSG_PING_CACHE) > 400:
                _MSG_PING_CACHE.pop(next(iter(_MSG_PING_CACHE)))

    # 2. Auto-translate incoming foreign messages in configured channels
    cfg = read_config()
    prefix = str(cfg.get("prefix") or ".")
    if content.startswith(prefix) or author_id == self_uid:
        return
    auto_chans = {c.strip() for c in str(cfg.get("translate_auto_channels") or "").split(",") if c.strip()}
    if cid in auto_chans:
        now = time.time()
        with _LOCK:
            if now - _AUTO_TRANSLATE_COOLDOWN.get(cid, 0.0) < 2.5:
                return
            _AUTO_TRANSLATE_COOLDOWN[cid] = now
        tgt = str(cfg.get("translate_target_lang") or "en").strip() or "en"
        ok, _, translated, detected = _translate_mymemory(content, target_lang=tgt)
        if ok and detected and detected.split("-")[0].lower() != tgt.split("-")[0].lower() and translated.strip().lower() != content.lower():
            send_text_to_discord(token, cid, f"[TRANSLATE {detected}->{tgt}] {ascii_clean(author_name)}: {clamp_text(translated, 400)}", bot=bot)


def _on_message_delete(msg_data, bot, token):
    if not isinstance(msg_data, dict):
        return
    mid = str(msg_data.get("id") or "")
    if not mid:
        return
    with _LOCK:
        hit = _MSG_PING_CACHE.pop(mid, None)
        if hit:
            _GHOST_PINGS.append(hit)
    if hit:
        try:
            from web_server import record_activity
            record_activity("GHOSTPING", f"Ghost ping from {hit['author_name']}", hit["content"][:100], "ALERT")
        except Exception:
            pass


def teardown(registry):
    with _LOCK:
        for ev in _TYPING_THREADS.values():
            ev.set()
        _TYPING_THREADS.clear()


def setup(registry):
    registry.register_command("firstmsg", handle_firstmsg, aliases=["firstmessage"], desc="Fetch jump link to the first message in a channel.", usage=".firstmsg [channel_id]", category="modular")
    registry.register_command("ghostping", handle_ghostping, aliases=["gp", "ghostpings"], desc="View captured ghost pings detected in channels.", usage=".ghostping [list|clear]", category="modular")
    registry.register_command("typing", handle_typing, aliases=["spoof"], desc="Spoof continuous typing status or hide outgoing typing calls.", usage=".typing <on|off|hide on/off|status>", owner_only=True, category="modular")
    registry.register_command("exportchat", handle_exportchat, aliases=["chatexport", "dumpchat"], desc="Export recent channel messages to a local .txt or .json file.", usage=".exportchat [count] [txt|json]", owner_only=True, category="modular")
    registry.register_command("translate", handle_translate, aliases=["tr", "tl"], desc="Translate text or toggle channel auto-translation.", usage=".translate [lang] <text> | auto <on|off>", category="modular")
    registry.register_command("transcribe", handle_transcribe, aliases=["stt", "voicetext"], desc="Transcribe a replied-to voice message or audio URL.", usage=".transcribe [url]", owner_only=True, category="modular")
    registry.register_command("srvbackup", handle_srvbackup, aliases=["backupservers", "guildbackup"], desc="Backup all joined server IDs and invite links cleanly to JSON.", usage=".srvbackup", owner_only=True, category="modular")
    registry.register_command("mutuals", handle_mutuals, aliases=["mutual"], desc="List mutual servers and mutual friends for a Discord user ID.", usage=".mutuals <user_id>", category="modular")
    registry.register_hook("on_message", _on_message)
    registry.register_hook("on_message_delete", _on_message_delete)
