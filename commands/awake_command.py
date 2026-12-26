"""
commands/awake_command.py — .awake command to view and control STORM GOD Always-Awake systems.
"""
import awake_engine
from utils import read_config, write_config


def handle_awake(args, state):
    prefix = (state or {}).get("prefix", ".")
    mgr = awake_engine.AWAKE_MANAGER
    sub = args[1].lower() if len(args) > 1 else "status"

    if sub in ("on", "enable", "start"):
        write_config({"awake_enabled": "true"})
        mgr.trigger_wake_cycle()
        snap = mgr.status_snapshot()
        return [
            "ALWAYS-AWAKE SYSTEM ENABLED",
            "------------------------------------------",
            f"Interval: {snap['interval_sec']}s",
            f"Target: {snap['resolved_target_url'] or '(waiting for RENDER_EXTERNAL_URL / keep_alive_url)'}",
            "Gateway watchdog + Render/Supabase heartbeat active.",
        ], "AWAKE SYSTEM ON", "Always-Awake system enabled."

    if sub in ("off", "disable", "stop"):
        write_config({"awake_enabled": "false"})
        mgr.trigger_wake_cycle()
        return [
            "ALWAYS-AWAKE SYSTEM PAUSED",
            "------------------------------------------",
            "Background self-ping and sleep lock paused.",
            f"Resume anytime: {prefix}awake on",
        ], "AWAKE SYSTEM OFF", "Always-Awake system paused."

    if sub == "ping":
        http_res = mgr.ping_http_now()
        db_res = mgr.ping_supabase_now()
        restarted = mgr.check_gateway_health()
        snap = mgr.status_snapshot()
        http_line = (
            f"HTTP {http_res['status_code']} ({http_res['latency_ms']}ms)"
            if http_res.get("ok")
            else f"FAILED ({http_res.get('error') or 'no URL'})"
        )
        db_line = (
            "OK" if db_res.get("ok") else ("Disabled" if not db_res.get("enabled") else f"Err: {db_res.get('error')}")
        )
        return [
            "AWAKE HEARTBEAT EXECUTED",
            "------------------------------------------",
            f"HTTP Ping: {http_line}",
            f"Target: {http_res.get('url') or '(none)'}",
            f"Supabase: {db_line}",
            f"Gateway Restarts Triggered: {len(restarted)} (Total: {snap['gateway_restarts']})",
        ], "AWAKE PING", f"Awake ping finished: {http_line} | Supabase: {db_line}"

    if sub == "url":
        if len(args) < 3:
            snap = mgr.status_snapshot()
            return [
                f"Resolved URL: {snap['resolved_target_url'] or '(none)'}",
                f"Saved Custom URL: {snap['keep_alive_url'] or '(none)'}",
                f"Usage: {prefix}awake url <https://your-app.onrender.com/healthz | clear>",
            ], "AWAKE URL", ""
        raw_url = " ".join(args[2:]).strip()
        if raw_url.lower() in ("clear", "none", "reset", "auto"):
            write_config({"keep_alive_url": ""})
            mgr.trigger_wake_cycle()
            return ["Custom keep-alive URL cleared (auto-discovery active)."], "AWAKE URL CLEARED", ""
        norm_url = awake_engine._normalize_health_url(raw_url)
        if not awake_engine.is_safe_public_url(norm_url):
            return [
                "REJECTED UNSAFE KEEP-ALIVE URL",
                "Provide a valid public http(s):// host URL.",
            ], "INVALID AWAKE URL", ""
        write_config({"keep_alive_url": norm_url})
        mgr.trigger_wake_cycle()
        return [
            "KEEP-ALIVE URL SAVED",
            "------------------------------------------",
            f"URL: {norm_url}",
        ], "AWAKE URL SAVED", f"Keep-alive URL set to {norm_url}"

    if sub in ("interval", "delay"):
        if len(args) < 3:
            return [f"Usage: {prefix}awake interval <seconds ({awake_engine.MIN_INTERVAL_SEC}-{awake_engine.MAX_INTERVAL_SEC})>"], "AWAKE INTERVAL", ""
        clamped = awake_engine._clamp_interval(args[2])
        write_config({"awake_interval_sec": str(clamped)})
        mgr.trigger_wake_cycle()
        return [
            "AWAKE INTERVAL UPDATED",
            "------------------------------------------",
            f"Interval: {clamped}s (under 900s cloud idle timeout)",
        ], "AWAKE INTERVAL", f"Awake interval updated to {clamped}s."

    if sub in ("sleep", "nosleep", "os"):
        mode = args[2].lower() if len(args) > 2 else "status"
        if mode in ("on", "true", "enable"):
            write_config({"awake_prevent_sleep": "true"})
            mgr.trigger_wake_cycle()
            return [
                "OS Sleep Lock: ENABLED (applied on daemon thread for non-cloud Windows hosts)",
            ], "AWAKE OS LOCK", ""
        if mode in ("off", "false", "disable"):
            write_config({"awake_prevent_sleep": "false"})
            mgr.trigger_wake_cycle()
            return ["OS Sleep Lock: DISABLED"], "AWAKE OS LOCK", ""

    snap = mgr.status_snapshot()
    ping_summary = (
        f"{snap['last_ping_status']} ({snap['last_ping_latency_ms']}ms)"
        if snap.get("last_ping_ok")
        else (snap.get("last_ping_error") or "No ping yet")
    )
    lines = [
        "STORM GOD ALWAYS-AWAKE STATUS",
        "------------------------------------------",
        f"State: {'ENABLED' if snap['enabled'] else 'PAUSED'} | Daemon: {'UP' if snap['running'] else 'STANDBY'}",
        f"Interval: {snap['interval_sec']}s | Cloud Mode: {snap['cloud_mode']}",
        f"Target: {snap['resolved_target_url'] or '(waiting for host/env)'}",
        f"HTTP Pings: {snap['ping_count']} (Fail: {snap['ping_fail_count']}) | Last: {ping_summary}",
        f"Gateway Watchdog: {snap['gateway_checks']} checks / {snap['gateway_restarts']} restarts",
        f"OS Sleep Lock: {'ON' if snap['prevent_sleep'] else 'OFF'}",
        "------------------------------------------",
        f"Cmds: {prefix}awake [on|off|ping|url <url>|interval <sec>|sleep <on|off>]",
    ]
    return lines, "AWAKE SYSTEM", ""
