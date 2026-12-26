"""
cogs/c-productivity.py — Personal Productivity & Dev Tools cog for STORM GOD.
Commands: .calc, .jsonfmt, .regex; (owner-only): .run, .passgen, .todo, .habit, .pomo, .clip, .sysstats, .speedtest, .upload, .note
"""

import ast
from datetime import date, datetime, timedelta, timezone
import json
import math
import operator
import os
import platform
import re
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time

import requests

from cogs._shared import DEFAULT_UA, ascii_clean, clamp_text, confine_path, get_conn, utc_now_str
from utils import BASE_DIR, read_config, send_file_to_discord, send_text_to_discord

COG = {
    "name": "c-productivity",
    "version": "1.0.0",
    "author": "rayzien",
    "category": "modular",
    "description": "Calculator, isolated code runner, JSON formatter, regex tester, passgen, SQLite todo/habits/notes, pomodoro, clipboard, system monitor, speedtest, safe upload.",
    "enabled": True,
}

UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")
EXPORTS_DIR = os.path.join(BASE_DIR, "exports")

_POMO_LOCK = threading.RLock()
_ACTIVE_POMOS = {}  # key -> {"event": Event, "end_ts": float, "mins": int}

_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_SAFE_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_SAFE_FUNCS = {
    "abs": abs, "round": round, "min": min, "max": max,
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "log": math.log, "log10": math.log10, "log2": math.log2, "exp": math.exp,
    "ceil": math.ceil, "floor": math.floor, "factorial": lambda n: math.factorial(int(n)) if 0 <= int(n) <= 50 else (_ for _ in ()).throw(ValueError("factorial range 0..50")),
}
_SAFE_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _safe_eval_node(node, env: dict):
    if isinstance(node, ast.Expression):
        return _safe_eval_node(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _SAFE_CONSTS:
            return _SAFE_CONSTS[node.id]
        raise ValueError(f"Unsafe or unknown identifier: {node.id}")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY:
        return _SAFE_UNARY[type(node.op)](_safe_eval_node(node.operand, env))
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Pow):
            base = _safe_eval_node(node.left, env)
            exp = _safe_eval_node(node.right, env)
            if abs(exp) > 200 or (isinstance(base, (int, float)) and abs(base) > 1_000_000 and abs(exp) > 10):
                raise ValueError("Exponent out of safe bounds.")
            return operator.pow(base, exp)
        if type(node.op) in _SAFE_BINOPS:
            return _SAFE_BINOPS[type(node.op)](_safe_eval_node(node.left, env), _safe_eval_node(node.right, env))
        raise ValueError("Unsupported binary operator.")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCS or node.keywords:
            raise ValueError("Unsafe function call.")
        args = [_safe_eval_node(a, env) for a in node.args]
        return _SAFE_FUNCS[node.func.id](*args)
    raise ValueError(f"Unsupported or unsafe syntax: {type(node).__name__}")


def _eval_math(expr_raw: str):
    cleaned = str(expr_raw or "").strip().replace("^", "**")
    if not cleaned:
        raise ValueError("Empty expression.")
    if len(cleaned) > 300:
        raise ValueError("Expression too long.")
    if "=" in cleaned:
        lhs, rhs = cleaned.split("=", 1)
        lt = ast.parse(lhs.strip(), mode="eval")
        rt = ast.parse(rhs.strip(), mode="eval")
        f0 = _safe_eval_node(lt, {"x": 0.0}) - _safe_eval_node(rt, {"x": 0.0})
        f1 = _safe_eval_node(lt, {"x": 1.0}) - _safe_eval_node(rt, {"x": 1.0})
        f2 = _safe_eval_node(lt, {"x": 2.0}) - _safe_eval_node(rt, {"x": 2.0})
        slope = f1 - f0
        if abs((f2 - f1) - slope) > 1e-6:
            raise ValueError("Only linear equations in 'x' are supported.")
        if abs(slope) < 1e-12:
            raise ValueError("No unique linear solution for x.")
        sol = -f0 / slope
        res_err = _safe_eval_node(lt, {"x": sol}) - _safe_eval_node(rt, {"x": sol})
        if abs(res_err) > 1e-5:
            raise ValueError("Only linear equations in 'x' are supported.")
        return f"x = {round(sol, 8) if abs(sol - round(sol)) > 1e-9 else int(round(sol))}"
    tree = ast.parse(cleaned, mode="eval")
    res = _safe_eval_node(tree, {})
    if isinstance(res, float) and res.is_integer():
        return int(res)
    return round(res, 10) if isinstance(res, float) else res


def _send_direct_text(token, channel_id, txt, bot=None):
    return send_text_to_discord(token, channel_id, txt, bot=bot)


def _send_local_file(token, channel_id, filepath, caption="", bot=None):
    return send_file_to_discord(token, channel_id, filepath, content=caption, bot=bot)


def handle_calc(ctx):
    expr = " ".join(ctx.args[1:]).strip()
    if not expr:
        usage = f"Usage: {ctx.prefix}calc <expression or linear eq>"
        return [usage], "MATH CALCULATOR", usage
    try:
        res = _eval_math(expr)
        return [f"Expr   : {clamp_text(expr, 100)}", f"Result : {res}"], "CALCULATOR", f"`{clamp_text(expr, 100)}` = **`{res}`**"
    except Exception as e:
        return [f"Calc error: {e}"], "CALCULATOR ERROR", f"Error: `{e}`"


def handle_run(ctx):
    cfg = read_config()
    if str(cfg.get("prod_allow_code_run") or "true").lower() == "false":
        return ["Code runner disabled in Settings."], "CODE RUNNER", "Code runner is disabled in Settings."
    if len(ctx.args) < 2:
        usage = f"Usage: {ctx.prefix}run [py|js] <code>"
        return [usage], "CODE RUNNER", usage

    lang = "py"
    code_start = 1
    if ctx.args[1].lower() in ("py", "python", "js", "node", "javascript"):
        lang = "js" if ctx.args[1].lower() in ("js", "node", "javascript") else "py"
        code_start = 2

    raw_after = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()
    if code_start == 2:
        raw_after = raw_after[len(ctx.args[1]) :].strip()
    raw_after = re.sub(r"^```[a-zA-Z]*\s*", "", raw_after)
    raw_after = re.sub(r"\s*```$", "", raw_after).strip()
    if not raw_after:
        return ["Provide code to execute."], "CODE RUNNER", "No code provided."

    os.makedirs(EXPORTS_DIR, exist_ok=True)
    clean_env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "LANG") if k in os.environ}
    if lang == "py":
        cmd_argv = [sys.executable, "-I", "-c", raw_after]
    else:
        node_bin = shutil.which("node")
        if not node_bin:
            return ["Node.js runtime not installed on host."], "CODE RUNNER", "Node.js is not available on this host."
        cmd_argv = [node_bin, "-e", raw_after]

    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd_argv,
            cwd=EXPORTS_DIR,
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=5,
        )
        ms = int((time.time() - t0) * 1000)
        out = ascii_clean(proc.stdout or "")
        err = ascii_clean(proc.stderr or "")
        combined = (out + ("\n[stderr]\n" + err if err else "")).strip() or "[no output]"
        lines = [f"Lang   : {lang.upper()} | Exit: {proc.returncode} | {ms}ms"]
        lines.extend(clamp_text(ln, 96) for ln in combined.splitlines()[:10])
        return lines, f"CODE RUNNER ({lang.upper()})", f"```text\n{clamp_text(combined, 1400)}\n```"
    except subprocess.TimeoutExpired:
        return ["Execution timed out after 5s."], "CODE RUNNER TIMEOUT", "Code execution exceeded 5s timeout."
    except Exception as e:
        return [f"Runner error: {e}"], "CODE RUNNER ERROR", f"Error: `{e}`"


def handle_jsonfmt(ctx):
    raw = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()
    raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw).strip()
    if not raw:
        usage = f"Usage: {ctx.prefix}jsonfmt <json string>"
        return [usage], "JSON FORMATTER", usage
    try:
        obj = json.loads(raw)
        pretty = json.dumps(obj, indent=2, ensure_ascii=True)
        lines = pretty.splitlines()[:16]
        return lines, "JSON FORMATTER", f"```json\n{clamp_text(pretty, 1600)}\n```"
    except json.JSONDecodeError as e:
        return [f"Invalid JSON at line {e.lineno} col {e.colno}: {e.msg}"], "JSON ERROR", f"Invalid JSON line {e.lineno} col {e.colno}: `{e.msg}`"


def handle_regex(ctx):
    raw = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()
    if "|" not in raw:
        usage = f"Usage: {ctx.prefix}regex <pattern> | <sample text>"
        return [usage], "REGEX TESTER", usage
    pat_raw, sample = raw.split("|", 1)
    pat_str = pat_raw.strip()
    flags = 0
    m_sl = re.fullmatch(r"/(.+)/([imsx]*)", pat_str)
    if m_sl:
        pat_str = m_sl.group(1)
        fmap = {"i": re.IGNORECASE, "m": re.MULTILINE, "s": re.DOTALL, "x": re.VERBOSE}
        for ch in m_sl.group(2):
            flags |= fmap.get(ch, 0)
    sample = sample.strip()[:2000]
    try:
        comp = re.compile(pat_str, flags)
    except re.error as e:
        return [f"Invalid regex: {e}"], "REGEX ERROR", f"Regex compile error: `{e}`"

    matches = list(comp.finditer(sample))
    lines = [f"Pattern : /{pat_str}/ | Matches: {len(matches)}"]
    for idx, m in enumerate(matches[:8], 1):
        grps = f" groups={m.groups()}" if m.groups() else ""
        lines.append(f"{idx}. [{m.start()}:{m.end()}] '{clamp_text(m.group(0), 50)}'{grps}")
    return lines, "REGEX TESTER", "\n".join(lines)


def handle_passgen(ctx):
    length = 20
    if len(ctx.args) > 1 and ctx.args[1].isdigit():
        length = max(12, min(64, int(ctx.args[1])))
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*()-_=+"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw) and any(c in "!@#$%^&*()-_=+" for c in pw)):
            break

    notes_ch = str(read_config().get("prod_notes_channel") or "").strip()
    if notes_ch.isdigit():
        ok = _send_direct_text(ctx.token, notes_ch, f"[PASSGEN] `{pw}`", bot=ctx.bot)
        if ok:
            return [f"Generated {length}-char password.", f"Delivered safely to notes channel #{notes_ch}."], "PASSWORD GENERATOR", f"Sent `{length}`-char random password to notes channel `<#{notes_ch}>`."
    if not ctx.guild_id:
        return [f"Generated {length}-char password in DM."], "PASSWORD GENERATOR", f"||`{pw}`||"
    return [f"Generated {length}-char password.", "Configure 'Recon & Notes Channel ID' in Settings (MOD_3) for safe delivery."], "PASSWORD GENERATOR", "Set `prod_notes_channel` in Settings or run in DM so your password is not exposed in server chat."


def handle_todo(ctx):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "list"
    with get_conn() as conn:
        if sub == "list":
            rows = conn.execute("SELECT id, title, category, done FROM todos ORDER BY done ASC, id DESC LIMIT 25").fetchall()
            if not rows:
                return ["Todo list is empty."], "TODO LIST", "No todos yet."
            lines = [f"[{'x' if r['done'] else ' '}] #{r['id']} ({ascii_clean(r['category'])}) {ascii_clean(r['title'])}" for r in rows]
            return lines, f"TODOS ({len(rows)})", "\n".join(lines)
        if sub == "add" and len(ctx.args) > 2:
            body = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()[3:].strip()
            cat, title = ("general", body)
            if "|" in body:
                c, t = body.split("|", 1)
                cat, title = c.strip() or "general", t.strip()
            if not title:
                return ["Provide task title."], "TODO LIST", "Provide a task title."
            cur = conn.execute("INSERT INTO todos (title, category, done, created_at) VALUES (?, ?, 0, ?)", (title[:200], cat[:40], utc_now_str()))
            return [f"Added #{cur.lastrowid} ({cat}): {clamp_text(title, 80)}"], "TODO ADDED", f"Added todo `#{cur.lastrowid}`: **{ascii_clean(title)}**"
        if sub in ("done", "check", "complete") and len(ctx.args) > 2 and ctx.args[2].isdigit():
            tid = int(ctx.args[2])
            conn.execute("UPDATE todos SET done = 1, done_at = ? WHERE id = ?", (utc_now_str(), tid))
            return [f"Completed todo #{tid}."], "TODO DONE", f"Marked todo `#{tid}` complete."
        if sub in ("del", "delete", "rm") and len(ctx.args) > 2 and ctx.args[2].isdigit():
            tid = int(ctx.args[2])
            conn.execute("DELETE FROM todos WHERE id = ?", (tid,))
            return [f"Deleted todo #{tid}."], "TODO DELETED", f"Deleted todo `#{tid}`."
        if sub == "clear":
            conn.execute("DELETE FROM todos WHERE done = 1")
            return ["Cleared completed todos."], "TODO LIST", "Cleared completed todos."
    usage = f"Usage: {ctx.prefix}todo <list | add [cat |] title | done <id> | del <id> | clear>"
    return [usage], "TODO LIST", usage


def handle_habit(ctx):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "list"
    today = datetime.now(timezone.utc).date()
    today_s = today.isoformat()
    yesterday_s = (today - timedelta(days=1)).isoformat()

    with get_conn() as conn:
        if sub == "list":
            rows = conn.execute("SELECT * FROM habits ORDER BY streak DESC, name ASC").fetchall()
            if not rows:
                return ["No habits tracked yet."], "HABIT TRACKER", f"Add/log one with `{ctx.prefix}habit log reading`."
            lines = [f"- {ascii_clean(r['name'])}: streak={r['streak']} (best={r['best_streak']}, total={r['total_count']}) last={r['last_done_date']}" for r in rows[:20]]
            return lines, "HABIT TRACKER", "\n".join(lines)
        if sub in ("log", "add", "done") and len(ctx.args) > 2:
            name = " ".join(ctx.args[2:]).strip().lower()[:60]
            row = conn.execute("SELECT * FROM habits WHERE name = ?", (name,)).fetchone()
            if not row:
                conn.execute("INSERT INTO habits (name, streak, best_streak, last_done_date, total_count, created_at) VALUES (?, 1, 1, ?, 1, ?)", (name, today_s, utc_now_str()))
                return [f"Started '{name}': streak=1 day(s)!"], "HABIT LOGGED", f"Logged **{name}**: streak `1` day!"
            if row["last_done_date"] == today_s:
                return [f"'{name}' already logged today (streak={row['streak']})."], "HABIT LOGGED", f"**{name}** already logged today (streak `{row['streak']}`)."
            new_streak = (int(row["streak"]) + 1) if row["last_done_date"] == yesterday_s else 1
            best = max(int(row["best_streak"]), new_streak)
            total = int(row["total_count"]) + 1
            conn.execute("UPDATE habits SET streak=?, best_streak=?, last_done_date=?, total_count=? WHERE name=?", (new_streak, best, today_s, total, name))
            return [f"Logged '{name}': streak={new_streak} (best={best}, total={total})"], "HABIT LOGGED", f"Logged **{name}**: streak `{new_streak}` (best `{best}`)!"
        if sub in ("del", "rm", "delete") and len(ctx.args) > 2:
            name = " ".join(ctx.args[2:]).strip().lower()
            conn.execute("DELETE FROM habits WHERE name = ?", (name,))
            return [f"Removed habit '{name}'."], "HABIT TRACKER", f"Deleted habit `{name}`."
    usage = f"Usage: {ctx.prefix}habit <list | log <name> | del <name>>"
    return [usage], "HABIT TRACKER", usage


def handle_pomo(ctx):
    cfg = read_config()
    try:
        def_mins = int(cfg.get("prod_pomo_minutes") or 25)
    except Exception:
        def_mins = 25
    key = (str(ctx.token or "")[:12], str(ctx.channel_id or ""))
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else str(def_mins)

    if sub in ("stop", "cancel", "off"):
        with _POMO_LOCK:
            item = _ACTIVE_POMOS.pop(key, None)
        if item:
            item["event"].set()
            return ["Pomodoro timer cancelled."], "POMODORO STOPPED", "Pomodoro timer cancelled."
        return ["No active Pomodoro timer."], "POMODORO", "No active Pomodoro timer."

    if sub == "status":
        with _POMO_LOCK:
            item = _ACTIVE_POMOS.get(key)
        if not item:
            return ["No active Pomodoro timer."], "POMODORO", "No active Pomodoro timer."
        rem = max(0, int(item["end_ts"] - time.time()))
        return [f"Remaining: {rem // 60}m {rem % 60}s"], "POMODORO STATUS", f"Pomodoro active: `{rem // 60}m {rem % 60}s` left."

    mins = max(1, min(90, int(sub) if sub.isdigit() else def_mins))
    with _POMO_LOCK:
        old = _ACTIVE_POMOS.pop(key, None)
        if old:
            old["event"].set()
        ev = threading.Event()
        _ACTIVE_POMOS[key] = {"event": ev, "end_ts": time.time() + mins * 60, "mins": mins}

    gw = getattr(ctx.bot, "gateway", None) if ctx.bot is not None else None
    if gw is not None and callable(getattr(gw, "send", None)):
        try:
            gw.send({"op": 3, "d": {"since": 0, "activities": [{"name": f"Focus ({mins}m)", "type": 0}], "status": "dnd", "afk": False}})
        except Exception:
            pass

    def _pomo_wait():
        if not ev.wait(mins * 60):
            if gw is not None and callable(getattr(gw, "send", None)):
                try:
                    gw.send({"op": 3, "d": {"since": 0, "activities": [], "status": "online", "afk": False}})
                except Exception:
                    pass
            _send_direct_text(ctx.token, ctx.channel_id, f"[POMODORO COMPLETE] {mins}m focus finished -- time for a break!", bot=ctx.bot)
        with _POMO_LOCK:
            if (_ACTIVE_POMOS.get(key) or {}).get("event") is ev:
                _ACTIVE_POMOS.pop(key, None)

    threading.Thread(target=_pomo_wait, name=f"sg-pomo-{ctx.channel_id}", daemon=True).start()
    return [f"Pomodoro started: {mins} minute(s)", "Presence set to DND (when gateway live)."], "POMODORO STARTED", f"Started `{mins}`-minute Pomodoro timer (DND enabled)."


def handle_clip(ctx):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "get"
    if sub == "set" and len(ctx.args) > 2:
        text_val = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()[3:].strip()
        try:
            if platform.system() == "Windows":
                subprocess.run(["clip.exe"], input=text_val.encode("utf-16-le"), timeout=5, check=True)
            else:
                import tkinter as tk
                r = tk.Tk()
                r.withdraw()
                r.clipboard_clear()
                r.clipboard_append(text_val)
                r.update()
                r.destroy()
            return [f"Copied {len(text_val)} char(s) to host clipboard."], "CLIPBOARD SET", f"Copied `{len(text_val)}` char(s) to clipboard."
        except Exception as e:
            return [f"Clipboard write failed: {e}"], "CLIPBOARD ERROR", f"Clipboard unavailable on this host: `{e}`"

    # Get clipboard
    try:
        if platform.system() == "Windows":
            proc = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard"], capture_output=True, text=True, timeout=5, check=True)
            val = proc.stdout.strip()
        else:
            import tkinter as tk
            r = tk.Tk()
            r.withdraw()
            val = r.clipboard_get()
            r.destroy()
        clean_val = clamp_text(val or "[empty]", 800)
        return [f"Clipboard: {clamp_text(clean_val, 140)}"], "CLIPBOARD", f"```text\n{clean_val}\n```"
    except Exception as e:
        return [f"Clipboard unavailable: {e}"], "CLIPBOARD ERROR", f"Clipboard unavailable on this host: `{e}`"


def handle_sysstats(ctx):
    cpu_cnt = os.cpu_count() or 1
    disk = shutil.disk_usage(BASE_DIR)
    disk_used_gb = disk.used / (1024 ** 3)
    disk_tot_gb = disk.total / (1024 ** 3)
    ram_str = "N/A"
    try:
        if platform.system() == "Windows":
            import ctypes
            class _MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            st = _MEMSTAT()
            st.dwLength = ctypes.sizeof(_MEMSTAT)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            tot_gb = st.ullTotalPhys / (1024 ** 3)
            used_gb = (st.ullTotalPhys - st.ullAvailPhys) / (1024 ** 3)
            ram_str = f"{used_gb:.1f}/{tot_gb:.1f} GB ({st.dwMemoryLoad}%)"
        elif os.path.exists("/proc/meminfo"):
            info = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as mf:
                for line in mf:
                    k, v = line.split(":", 1)
                    info[k.strip()] = int(v.strip().split()[0])
            tot = info.get("MemTotal", 0) / (1024 ** 2)
            avail = info.get("MemAvailable", 0) / (1024 ** 2)
            ram_str = f"{tot - avail:.1f}/{tot:.1f} GB"
    except Exception:
        pass
    lines = [
        f"Host : {platform.system()} {platform.release()} ({platform.machine()})",
        f"CPU  : {cpu_cnt} logical core(s)",
        f"RAM  : {ram_str}",
        f"Disk : {disk_used_gb:.1f}/{disk_tot_gb:.1f} GB ({int(disk.used * 100 / max(1, disk.total))}%)",
    ]
    return lines, "SYSTEM STATS", "\n".join(lines)


def handle_speedtest(ctx):
    try:
        t0 = time.perf_counter()
        ping_r = requests.get("https://speed.cloudflare.com/__down?bytes=0", headers={"User-Agent": DEFAULT_UA}, timeout=6)
        ping_ms = int((time.perf_counter() - t0) * 1000)

        t1 = time.perf_counter()
        dl_r = requests.get("https://speed.cloudflare.com/__down?bytes=2500000", headers={"User-Agent": DEFAULT_UA}, timeout=15)
        dl_sec = max(0.01, time.perf_counter() - t1)
        dl_mbps = (len(dl_r.content) * 8) / (dl_sec * 1_000_000)

        t2 = time.perf_counter()
        ul_r = requests.post("https://speed.cloudflare.com/__up", data=b"0" * 524288, headers={"User-Agent": DEFAULT_UA}, timeout=15)
        ul_sec = max(0.01, time.perf_counter() - t2)
        ul_mbps = (524288 * 8) / (ul_sec * 1_000_000)

        lines = [
            f"Ping     : {ping_ms} ms (Cloudflare edge HTTP {ping_r.status_code})",
            f"Download : {dl_mbps:.2f} Mbps ({len(dl_r.content) // 1024} KB in {dl_sec:.2f}s)",
            f"Upload   : {ul_mbps:.2f} Mbps (512 KB in {ul_sec:.2f}s | HTTP {ul_r.status_code})",
        ]
        return lines, "HOST SPEEDTEST", "\n".join(lines)
    except Exception as e:
        return [f"Speedtest failed: {e}"], "SPEEDTEST ERROR", f"Speedtest error: `{e}`"


def handle_upload(ctx):
    rel = " ".join(ctx.args[1:]).strip()
    if not rel:
        usage = f"Usage: {ctx.prefix}upload <relative_file_in_uploads_or_downloads>"
        return [usage], "LOCAL FILE UPLOADER", usage

    os.makedirs(UPLOADS_DIR, exist_ok=True)
    os.makedirs(DOWNLOADS_DIR, exist_ok=True)
    target_path = None
    last_err = ""
    for base in (UPLOADS_DIR, DOWNLOADS_DIR):
        try:
            cand = confine_path(base, rel)
            if os.path.isfile(cand):
                target_path = cand
                break
        except ValueError as ve:
            last_err = str(ve)

    if not target_path:
        msg = last_err or f"File not found inside uploads/ or downloads/: {ascii_clean(rel)}"
        return [msg], "UPLOAD BLOCKED", msg
    if os.path.getsize(target_path) > 9_500_000:
        return ["File exceeds 9.5 MB Discord upload cap."], "UPLOAD TOO LARGE", "File exceeds 9.5 MB upload cap."

    ok = _send_local_file(ctx.token, ctx.channel_id, target_path, f"Uploaded: {os.path.basename(target_path)}", bot=ctx.bot)
    if not ok:
        return ["Discord upload failed."], "UPLOAD FAILED", "Discord rejected file upload."
    return [f"Uploaded: {os.path.basename(target_path)}"], "FILE UPLOADED", f"Uploaded `{os.path.basename(target_path)}`."


def handle_note(ctx):
    sub = ctx.args[1].lower() if len(ctx.args) > 1 else "list"
    with get_conn() as conn:
        if sub == "list":
            rows = conn.execute("SELECT id, title, category, updated_at FROM notes ORDER BY id DESC LIMIT 20").fetchall()
            lines = [f"#{r['id']} [{ascii_clean(r['category'])}] {ascii_clean(r['title'])} ({r['updated_at']})" for r in rows] or ["No notes saved yet."]
            return lines, f"NOTES VAULT ({len(rows)})", "\n".join(lines)
        if sub == "add" and len(ctx.args) > 2:
            raw = ctx.content[len(ctx.prefix) + len(ctx.cmd) :].strip()[3:].strip()
            parts = [p.strip() for p in raw.split("|")]
            title = parts[0] if parts and parts[0] else "Untitled"
            cat = parts[1] if len(parts) >= 3 and parts[1] else "general"
            body = parts[2] if len(parts) >= 3 else (parts[1] if len(parts) == 2 else title)
            cur = conn.execute("INSERT INTO notes (title, category, body, updated_at) VALUES (?, ?, ?, ?)", (title[:120], cat[:40], body[:2000], utc_now_str()))
            return [f"Saved note #{cur.lastrowid} [{cat}]: {clamp_text(title, 60)}"], "NOTE SAVED", f"Saved note `#{cur.lastrowid}`: **{ascii_clean(title)}**"
        if sub == "search" and len(ctx.args) > 2:
            q = f"%{' '.join(ctx.args[2:]).strip()}%"
            rows = conn.execute("SELECT id, title, category, body FROM notes WHERE title LIKE ? OR category LIKE ? OR body LIKE ? ORDER BY id DESC LIMIT 12", (q, q, q)).fetchall()
            lines = [f"#{r['id']} [{ascii_clean(r['category'])}] {ascii_clean(r['title'])}: {clamp_text(r['body'], 60)}" for r in rows] or ["No matching notes."]
            return lines, "NOTE SEARCH", "\n".join(lines)
        if sub == "get" and len(ctx.args) > 2 and ctx.args[2].isdigit():
            r = conn.execute("SELECT * FROM notes WHERE id = ?", (int(ctx.args[2]),)).fetchone()
            if not r:
                return ["Note not found."], "NOTE VAULT", "Note not found."
            lines = [f"#{r['id']} [{ascii_clean(r['category'])}] {ascii_clean(r['title'])}", clamp_text(r["body"], 400)]
            return lines, f"NOTE #{r['id']}", f"**{ascii_clean(r['title'])}** [{ascii_clean(r['category'])}]\n{clamp_text(r['body'], 1400)}"
        if sub in ("del", "rm", "delete") and len(ctx.args) > 2 and ctx.args[2].isdigit():
            conn.execute("DELETE FROM notes WHERE id = ?", (int(ctx.args[2]),))
            return [f"Deleted note #{ctx.args[2]}."], "NOTE DELETED", f"Deleted note `#{ctx.args[2]}`."
    usage = f"Usage: {ctx.prefix}note <list | add title | cat | body | search q | get id | del id>"
    return [usage], "NOTES VAULT", usage


def teardown(registry):
    with _POMO_LOCK:
        for item in _ACTIVE_POMOS.values():
            item["event"].set()
        _ACTIVE_POMOS.clear()


def setup(registry):
    registry.register_command("calc", handle_calc, aliases=["math", "solve"], desc="Safe math & linear algebra calculator.", usage=".calc <expression>", category="modular")
    registry.register_command("run", handle_run, aliases=["exec", "pyrun"], desc="Run isolated Python or Node.js snippets safely.", usage=".run [py|js] <code>", owner_only=True, category="modular")
    registry.register_command("jsonfmt", handle_jsonfmt, aliases=["json", "prettyjson"], desc="Pretty-print and validate JSON strings.", usage=".jsonfmt <json>", category="modular")
    registry.register_command("regex", handle_regex, aliases=["re"], desc="Test regular expressions against sample text.", usage=".regex <pattern> | <sample>", category="modular")
    registry.register_command("passgen", handle_passgen, aliases=["pwgen"], desc="Generate a random strong password cleanly.", usage=".passgen [length]", owner_only=True, category="modular")
    registry.register_command("todo", handle_todo, aliases=["tasks"], desc="Manage personal todos stored in SQLite.", usage=".todo <list|add|done|del|clear>", owner_only=True, category="modular")
    registry.register_command("habit", handle_habit, aliases=["streak"], desc="Track daily habit streaks in SQLite.", usage=".habit <list|log|del>", owner_only=True, category="modular")
    registry.register_command("pomo", handle_pomo, aliases=["pomodoro", "focus"], desc="Start a Pomodoro focus timer with DND status.", usage=".pomo [minutes|stop|status]", owner_only=True, category="modular")
    registry.register_command("clip", handle_clip, aliases=["clipboard"], desc="Read from or copy to host system clipboard.", usage=".clip [get|set text]", owner_only=True, category="modular")
    registry.register_command("sysstats", handle_sysstats, aliases=["stats", "host"], desc="Display host CPU, RAM, and disk usage.", usage=".sysstats", owner_only=True, category="modular")
    registry.register_command("speedtest", handle_speedtest, aliases=["nettest"], desc="Run real HTTP ping/download/upload benchmark.", usage=".speedtest", owner_only=True, category="modular")
    registry.register_command("upload", handle_upload, aliases=["sendlocal"], desc="Safely upload a file from uploads/ or downloads/.", usage=".upload <filename>", owner_only=True, category="modular")
    registry.register_command("note", handle_note, aliases=["notes", "vault"], desc="Markdown notes vault stored in SQLite.", usage=".note <list|add|search|get|del>", owner_only=True, category="modular")
