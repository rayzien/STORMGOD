"""
commands/history_command.py — Paginated Catch History Command (Pure ASCII)
"""
import math
from web_server import load_history


def handle_history(bot, token, channel_id, args, state):
    """
    Renders paginated catch history in clean ASCII format.
    Usage:
      .history      -> Page 1
      .history 2    -> Page 2
    """
    prefix = state.get("prefix", ".")
    logs = load_history()

    page = 1
    if len(args) > 1:
        try:
            page = int(args[1])
        except ValueError:
            page = 1

    per_page = 5
    total_logs = len(logs)
    total_pages = max(1, math.ceil(total_logs / per_page))
    page = max(1, min(page, total_pages))

    start_idx = (page - 1) * per_page
    end_idx = start_idx + per_page
    page_logs = logs[start_idx:end_idx]

    lines = [
        f"Total Records: {total_logs} | Page: {page}/{total_pages}",
        "------------------------------------------",
    ]

    if not page_logs:
        lines.append("No catch records found in history database.")
    else:
        for idx, entry in enumerate(page_logs, start=start_idx + 1):
            name = str(entry.get("name", "Unknown")).upper()
            rarity = str(entry.get("rarity", "COMMON")).upper()
            status = str(entry.get("status", "success")).upper()
            t_str = entry.get("time", "")
            details = entry.get("details", "")
            lvl_str = f"Lvl {details}" if details and str(details).isdigit() else "Lvl ?"
            lines.append(f"{idx}. {name} ({rarity}, {lvl_str}) - {status} [{t_str}]")

    lines.append("------------------------------------------")
    lines.append(f"Nav: {prefix}history <page> (e.g. {prefix}history {min(total_pages, page + 1)})")

    card_title = f"CATCH HISTORY (PAGE {page}/{total_pages})"
    text_msg = f"Records {start_idx + 1}-{min(end_idx, total_logs)} of {total_logs} | Next: `{prefix}history {min(total_pages, page + 1)}`"
    return lines, card_title, text_msg
