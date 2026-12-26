"""
commands/purge_commands.py — Channel Self-Purge Command for STORM GOD
Deletes self messages gracefully across one or all target channels with 429 Retry-After
backoff on both GET and DELETE, plus immediate 401/403 abort protection.
"""
import time

from utils import discord_api_headers, discord_http_request, get_self_id, normalize_token, safe_session_user


def _request_with_retry(method_name, url, token, headers, timeout=10):
    r = discord_http_request(method_name, url, token, headers=headers, content_type=None, timeout=timeout)
    if getattr(r, "status_code", None) == 429:
        retry_s = 1.0
        try:
            retry_s = min(5.0, max(0.05, float((r.json() or {}).get("retry_after", 1.0))))
        except Exception:
            retry_s = 1.0
        time.sleep(retry_s)
        r = discord_http_request(method_name, url, token, headers=headers, content_type=None, timeout=timeout)
    return r


def handle_purge(bot, token, channel_id, author_id, args, state):
    """
    Usage:
      .purge          -> Deletes last 10 self messages in current channel
      .purge 25       -> Deletes last 25 self messages in current channel
      .purge all      -> Deletes self messages across configured target channels + current channel
    """
    target_count = 10
    is_all = False
    if len(args) > 1:
        sub = args[1].lower()
        if sub == "all":
            is_all = True
            target_count = 500
        elif sub.isdigit():
            target_count = max(1, min(int(sub), 500))

    tok = normalize_token(token or "")
    headers = discord_api_headers(tok)

    sess_uid = str((safe_session_user(getattr(bot, "gateway", None)) or {}).get("id") or "")
    target_uid = str(sess_uid or get_self_id(tok) or author_id or "")
    if not tok or not target_uid:
        return ["Missing valid token or user ID for purge."], "PURGE ERROR", ""

    if is_all:
        raw_targets = str((state or {}).get("target_channel") or "").split(",")
        channels_to_purge = []
        for cid in raw_targets + [str(channel_id)]:
            clean_cid = cid.strip()
            if clean_cid and clean_cid not in channels_to_purge:
                channels_to_purge.append(clean_cid)
    else:
        channels_to_purge = [str(channel_id)]

    deleted = 0
    aborted_status = 0
    deadline = time.monotonic() + 90.0

    try:
        for ch_id in channels_to_purge:
            if aborted_status or deleted >= target_count or time.monotonic() >= deadline:
                break
            before_id = None
            pages_scanned = 0
            while pages_scanned < 10 and deleted < target_count and time.monotonic() < deadline:
                pages_scanned += 1
                url = f"https://discord.com/api/v9/channels/{ch_id}/messages?limit=100"
                if before_id:
                    url += f"&before={before_id}"
                r = _request_with_retry("GET", url, tok, headers, timeout=10)
                if r.status_code in (401, 403, 429):
                    aborted_status = r.status_code
                    break
                if r.status_code != 200:
                    break
                msgs = r.json() or []
                if not msgs:
                    break

                before_id = msgs[-1].get("id")
                self_msgs = [m for m in msgs if str((m.get("author") or {}).get("id") or "") == target_uid]
                for m in self_msgs:
                    if deleted >= target_count or time.monotonic() >= deadline:
                        break
                    mid = m.get("id")
                    if not mid:
                        continue
                    del_url = f"https://discord.com/api/v9/channels/{ch_id}/messages/{mid}"
                    dr = _request_with_retry("DELETE", del_url, tok, headers, timeout=10)
                    if dr.status_code in (200, 204):
                        deleted += 1
                        time.sleep(0.35)
                    elif dr.status_code in (401, 403, 429):
                        aborted_status = dr.status_code
                        break

                if aborted_status or len(msgs) < 100 or not before_id:
                    break

        mode_str = f"ALL ({len(channels_to_purge)} ch)" if is_all else f"TARGET ({target_count})"
        status_note = f"Aborted on HTTP {aborted_status}" if aborted_status else "Complete"
        lines = [
            f"Purge Mode: {mode_str}",
            f"Deleted: {deleted} self message(s)",
            "------------------------------------------",
            f"Channel: {channel_id}",
            f"Status: {status_note}",
        ]
        return lines, "MASS PURGE" if is_all else "CHANNEL PURGE", ""
    except Exception as e:
        return [f"Purge Error: {e}"], "PURGE FAILED", f"Purge error: {e}"
