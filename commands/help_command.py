"""
help_command.py — Full Help System for STORM GOD
Renders premium help image with ALL commands and interactive navigation buttons.
"""
import re

COMMANDS_DOC = {
    "core": {
        "title": "CORE MODULES",
        "tag": "[CORE]",
        "icon": "[*]",
        "description": "Essential system utilities & channel controls",
        "commands": {
            "help": ("Display command list, submenus, or detailed usage.", ".help [category | command]"),
            "ping": ("Check node connection latency and gateway health.", ".ping"),
            "status": ("View STORM GOD engine status and credits.", ".status"),
            "history": ("View paginated event history log entries.", ".history [page]"),
            "mode": ("Switch access between Private (self) and Public (all).", ".mode [private | public]"),
            "allow": ("Enable bot listening and commands in a channel.", ".allow [channel_id]"),
            "block": ("Disable bot listening and commands in a channel.", ".block [channel_id]"),
            "purge": ("Delete sent messages in channel or across servers.", ".purge [count | all]"),
            "prefix": ("Change system command prefix.", ".prefix [char]"),
            "say": ("Send a custom message to the current channel.", ".say [text]"),
            "cid": ("Display the current channel ID.", ".cid"),
            "uid": ("Get user ID of yourself or a mentioned user.", ".uid [@user]"),
            "awake": ("Control Always-Awake keep-alive pings & watchdog.", ".awake [status | on | off | ping | url <url> | interval <sec>]"),
            "search": ("Search the web for reference summaries & links.", ".search <query> [page]")
        }
    },
    "farm": {
        "title": "AUTOMATION MODULES",
        "tag": "[AUTO]",
        "icon": "[+]",
        "description": "Automation & failsafe controls",
        "commands": {
            "dark": ("Toggle STORM GOD automation engine (ON/OFF).", ".dark"),
            "cooldown": ("Display active rate-limit & cooldown status.", ".cooldown"),
            "stop": ("Emergency halt automation engine.", ".stop")
        }
    },
    "prompts": {
        "title": "PROMPT MODULES",
        "tag": "[PROMPTS]",
        "icon": "[?]",
        "description": "Interactive confirmation prompts",
        "commands": {
            "yes / accept": ("Confirm active system verification prompt.", ".yes OR .accept"),
            "no / disagree": ("Cancel active prompt.", ".no OR .disagree")
        }
    },
    "premium": {
        "title": "PREMIUM MODULES",
        "tag": "[PREMIUM]",
        "icon": "[#]",
        "description": "Exclusive upgrades & enterprise capabilities",
        "commands": {
            "premium": ("List all available premium features and license info.", ".premium")
        }
    },
    "music": {
        "title": "YT-DLP MUSIC SYSTEM",
        "tag": "[MUSIC]",
        "icon": "[~]",
        "description": "Multi-source music downloader, search, player & VC stream controls",
        "commands": {
            "mdl": ("Direct download music from YT or other supported sites.", ".mdl <url or query>"),
            "msearch": ("Search music in real time (supports sc:, yt:, bil:, dm:).", ".msearch <song / artist>"),
            "ms / mn": ("Turn pages (n/p) or download 1 / multiple tracks.", ".ms [n | p | 1 2 3 4 | 1-4]"),
            "mq": ("Show all music quality presets or set active quality.", ".mq [show | set highest]"),
            "mplay / play": ("Extract, queue, and stream audio in VC if connected.", ".mplay <song name or URL>"),
            "vcjoin": ("Join your current or given Voice Channel (DAVE E2EE).", ".vcjoin [vc_channel_id]"),
            "vcmusic": ("Join VC & stream live audio (or extract direct link).", ".vcmusic [vc_id] <song or URL>"),
            "vcleave": ("Disconnect from the active Voice Channel.", ".vcleave"),
            "vmsg": ("Send any song, URL, or reply attachment as a Voice Message.", ".vmsg <song or URL> (or reply)"),
            "vcvideo": ("Inspect voice video stream codecs & resolutions.", ".vcvideo <query or URL>"),
            "minfo": ("Inspect track technical specs & codecs.", ".minfo <song name or URL>"),
            "mqueue": ("Display active playlist and queued tracks.", ".mqueue"),
            "mstop": ("Halt music engine and clear channel queue.", ".mstop"),
            "skip": ("Skip currently playing track.", ".skip"),
            "like / mlike": ("Like a song or video into separate liked DB.", ".like [music|video] <url or query> | .like last"),
            "liked / mliked": ("Browse, search, download, or delete liked items.", ".liked [all|music|video|search <q>|dl <id>|del <id>]")
        }
    },
    "video": {
        "title": "VIDEO DOWNLOADER",
        "tag": "[VIDEO]",
        "icon": "[>]",
        "description": "Multi-source video downloader & web extractor (YT, TikTok, IG, X & 1000+ sites)",
        "commands": {
            "vdl": ("Direct download video from YT or other supported sites.", ".vdl <url or query>"),
            "vsearch": ("Search videos in real time (supports yt:, bil:, dm:).", ".vsearch <query>"),
            "vs / vn": ("Turn pages (n/p) or download 1 / multiple videos.", ".vs [n | p | 1 2 3 4 | 1-4]"),
            "vq": ("Show all video quality presets or set active quality.", ".vq [show | set highest]"),
            "extract": ("Extract downloadable/streamable video URLs from any public website.", ".extract <url | dl <n> | audio <n> | raw <n> | n | p>"),
            "xdl": ("Shortcut to download stream(s) from the last .extract list.", ".xdl <num> [num2 ...]")
        }
    },
    "utility": {
        "title": "UTILITY & AUTOMATION",
        "tag": "[UTILITY]",
        "icon": "[*]",
        "description": "AFK auto-responder, snipe, keyword auto-reply & donation portal",
        "commands": {
            "afk": ("Toggle AFK mode or set away message.", ".afk [on <msg> | off | status]"),
            "snipe": ("Retrieve the last deleted message in current channel.", ".snipe [index]"),
            "autoreply": ("Manage keyword auto-responder triggers.", ".autoreply [add <kw> = <resp> | list | remove]"),
            "suser": ("Search users by username/name in one server ID or all servers.", ".suser <server_id | this | all> <name>"),
            "donate": ("View STORM GOD developer support & donation info.", ".donate")
        }
    },
    "sticker": {
        "title": "STICKER MANAGER",
        "tag": "[STICKER]",
        "icon": "[#]",
        "description": "Collect & send server stickers anywhere",
        "commands": {
            "add sticker": ("Collect all stickers from current server.", ".add sticker"),
            "c": ("View sticker collection by server.", ".c [server_name]"),
            "sticker": ("Send a collected sticker by name.", ".sticker <name>")
        }
    },
    "emoji": {
        "title": "EMOJI MANAGER",
        "tag": "[EMOJI]",
        "icon": "[:)]",
        "description": "Use custom emojis without Nitro — send as image links",
        "commands": {
            "e": ("Send a custom emoji as image URL (no Nitro).", ".e <emoji_name> OR .e <number>"),
            "efind": ("Show all emojis from current server (numbered).", ".efind [number]"),
            "elist": ("List all custom emojis across your servers.", ".elist [page]"),
            "esearch": ("Search emojis by name fragment.", ".esearch <query>")
        }
    },
    "cogs": {
        "title": "PLUG-IN COGS",
        "tag": "[COGS]",
        "icon": "[+]",
        "description": "Hot-reloadable plug-and-play cog system manager",
        "commands": {
            "cog": ("List, info, load, unload, reload, enable, disable or create cogs.", ".cog [list|info|load|unload|reload|enable|disable|create]"),
            "save": ("Reply to a message to save its full content to SQLite DB.", ".save [optional note]"),
            "saved": ("Browse, view, search, or delete saved messages.", ".saved [list <p> | <id> | search <q> | del <id>]")
        }
    }
}

COMMAND_SUGGESTIONS = {
    "farm": "dark",
    "on": "dark",
    "off": "dark",
    "start": "dark",
    "cmds": "help",
    "menu": "help",
    "helpp": "help",
    "info": "status",
    "hist": "history",
    "loots": "history",
    "clear": "purge",
    "del": "purge",
    "delete": "purge",
    "purgeall": "purge",
    "channel": "cid",
    "user": "uid",
    "buy": "premium",
    "upgrade": "premium",
    "song": "mdl",
    "audio": "mdl",
    "mdownload": "mdl",
    "vdownload": "vdl",
    "m": "mplay",
    "searchm": "msearch",
    "searchv": "vsearch",
    "vc": "vcmusic",
    "vcplay": "vcmusic",
    "joinvc": "vcjoin",
    "leavevc": "vcleave",
    "voicemsg": "vmsg",
    "vm": "vmsg",
    "sendvoice": "vmsg",
    "video": "vdl",
    "away": "afk",
    "snip": "snipe",
    "ar": "autoreply",
    "autoresponder": "autoreply",
    "tip": "donate",
    "emoji": "e",
    "emote": "e",
    "stickers": "c",
    "collection": "c",
    "plugin": "cog",
    "plugins": "cog",
    "cogs": "cog",
    "saves": "saved",
    "vextract": "extract",
    "ext": "extract",
    "stream": "extract",
    "mquality": "mq",
    "vquality": "vq",
    "finduser": "suser",
    "searchuser": "suser",
    "favs": "liked",
    "favorites": "liked"
}


def get_help_manifest(prefix, query=None):
    """
    Generates the full help system.
    - No query: Returns overview with ALL categories + navigation buttons
    - With query: Returns detailed category view
    """
    prefix = prefix or "."
    query = query.strip().lower() if query else ""

    # Merge dynamically loaded plug-and-play cog categories
    all_docs = dict(COMMANDS_DOC)
    try:
        from cog_manager import get_cog_manager
        for cog_key, cog_doc in get_cog_manager().get_help_categories().items():
            if cog_key not in all_docs:
                all_docs[cog_key] = cog_doc
    except Exception:
        pass

    # Category-specific help
    if query in all_docs:
        cat_data = all_docs[query]
        lines = [
            f"{cat_data['icon']}  {cat_data['title']}",
            f"    {cat_data['description']}",
            "══════════════════════════════════════════"
        ]
        text_lines = [
            f"**{cat_data['icon']} {cat_data['title']}** — *{cat_data['description']}*",
            "```"
        ]
        
        for cmd_name, (desc, usage) in cat_data["commands"].items():
            lines.append(f"  {prefix}{cmd_name.split()[0]}")
            lines.append(f"    {desc}")
            lines.append(f"    Usage: {usage.replace('.', prefix)}")
            lines.append("")
            text_lines.append(f"{usage.replace('.', prefix)} — {desc}")
            
        text_lines.append("```")
        
        # Back button
        components = [
            {
                "type": 1,
                "components": [
                    {
                        "type": 2,
                        "style": 2,
                        "label": "< Back to Help",
                        "custom_id": "help_back"
                    }
                ]
            }
        ]
        
        return lines, cat_data["title"], "\n".join(text_lines), components

    # Main help overview — show ALL categories with command counts
    categories = list(all_docs.keys())
    total_commands = sum(len(cat["commands"]) for cat in all_docs.values())
    
    lines = [
        "STORM GOD — COMMAND CENTER",
        f"    {total_commands} commands across {len(categories)} modules",
        "══════════════════════════════════════════",
        ""
    ]
    
    for cat_key in categories:
        cat = all_docs[cat_key]
        cmd_count = len(cat["commands"])
        lines.append(f"{cat['icon']}  {cat['title']}  [{cmd_count} cmds]")
        lines.append(f"    {cat['description']}")
        # Show first 3 command names inline
        cmd_names = list(cat["commands"].keys())[:3]
        preview = " | ".join(f"{prefix}{c.split()[0]}" for c in cmd_names)
        if len(cat["commands"]) > 3:
            preview += f" +{len(cat['commands']) - 3} more"
        lines.append(f"    {preview}")
        lines.append("")
    
    lines.append("══════════════════════════════════════════")
    lines.append(f"Type {prefix}help <category> for detailed usage")
    lines.append("github.com/rayzien/stormgod")

    text_msg = f"**[ STORM GOD — COMMAND CENTER ]**\n"
    for cat_key in categories:
        cat = all_docs[cat_key]
        text_msg += f"• {cat['icon']} **{cat['title']}**: `{prefix}help {cat_key}`\n"
    text_msg += f"\n*{total_commands} commands — Use `{prefix}help <category>` for details.*"

    # Navigation buttons for each category
    button_rows = []
    row = []
    styles = [1, 1, 1, 1, 3, 3, 4, 4]  # Varied button colors
    for i, cat_key in enumerate(categories):
        cat = all_docs[cat_key]
        row.append({
            "type": 2,
            "style": styles[i % len(styles)],
            "label": cat["title"][:20],
            "custom_id": f"help_{cat_key}"
        })
        if len(row) >= 4:
            button_rows.append({"type": 1, "components": row})
            row = []
    if row:
        button_rows.append({"type": 1, "components": row})
    
    return lines, "STORM GOD HELP CENTER", text_msg, button_rows


def handle_unknown_command(cmd, prefix):
    suggestion = COMMAND_SUGGESTIONS.get(cmd)
    lines = [
        f"Unknown Command: '{cmd}'",
        f"Suggested Alternative: {prefix}{suggestion}" if suggestion else f"Type {prefix}help to see available commands.",
        f"Status: COMMAND UNRESOLVED"
    ]
    if suggestion:
        text_msg = f"Unknown command `{prefix}{cmd}`. Did you mean `{prefix}{suggestion}`? Type `{prefix}help` for all commands."
    else:
        text_msg = f"Unknown command `{prefix}{cmd}`. Type `{prefix}help` to view all available commands."
    return lines, "Command Not Found", text_msg


_PREFIX_TOKEN_RE = re.compile(r"(?:^|(?<=[\s|`(\[]))\.(?=[a-zA-Z])")

_BUILTIN_ALIASES = {
    "cog": ["cogs", "plugin", "plugins"],
    "history": ["hist", "logs", "loots"],
    "mode": ["public", "private"],
    "purge": ["purgeall"],
    "yes": ["accept"],
    "no": ["disagree"],
    "afk": ["away"],
    "snipe": ["snip"],
    "autoreply": ["ar", "autoresponder", "trigger", "triggers"],
    "vmsg": ["voicemsg", "vm", "sendvoice"],
    "vcjoin": ["vcconnect", "joinvc"],
    "vcleave": ["vcdisc", "vcdc", "leavevc"],
    "donate": ["donations", "tip", "support"],
    "awake": ["keepalive", "keepawake"],
    "search": ["google", "find", "web"],
    "elist": ["emojis"],
    "mdl": ["mdownload"],
    "msearch": ["searchmusic"],
    "ms": ["mselect", "mn"],
    "mplay": ["play", "music"],
    "vcmusic": ["vcaudio", "vcplay"],
    "vcvideo": ["vcstream"],
    "mq": ["mquality", "quality"],
    "vdl": ["vdownload"],
    "vsearch": ["searchvideo"],
    "vs": ["vselect", "vn"],
    "vq": ["vquality"],
    "mqueue": ["queue"],
    "mstop": ["stopmusic", "vcstop"],
    "skip": ["mskip"],
}

_BUILTIN_OWNER_ONLY = {
    "purge", "prefix", "allow", "block", "mode", "cog", "say", "afk",
    "save", "saved", "autoreply", "dark", "stop", "cooldown", "mq", "vq",
    "add sticker", "awake",
}

COMMAND_EXAMPLES = {
    # Core & Automation
    "help": [".help", ".help music", ".help osint"],
    "ping": [".ping"],
    "status": [".status"],
    "history": [".history", ".history 2"],
    "mode": [".mode private", ".mode public"],
    "allow": [".allow", ".allow 123456789012345678"],
    "block": [".block", ".block 123456789012345678"],
    "purge": [".purge 25", ".purge all"],
    "prefix": [".prefix !", ".prefix ."],
    "say": [".say Hello everyone!"],
    "cid": [".cid"],
    "uid": [".uid", ".uid @username"],
    "awake": [".awake status", ".awake on", ".awake ping"],
    "search": [".search ffmpeg opus encoding", ".search yt-dlp formats 2"],
    "dark": [".dark"],
    "cooldown": [".cooldown"],
    "stop": [".stop"],
    "yes": [".yes", ".accept"],
    "no": [".no", ".disagree"],
    "premium": [".premium"],
    # Music & VC
    "mdl": [".mdl https://youtu.be/dQw4w9WgXcQ", ".mdl kavinsky nightcall"],
    "msearch": [".msearch synthwave chill", ".msearch sc:daft punk"],
    "ms": [".ms 1", ".ms 1 2 3", ".ms n"],
    "mq": [".mq show", ".mq set highest", ".mq set 192"],
    "mplay": [".mplay midnight city", ".mplay https://youtu.be/dQw4w9WgXcQ"],
    "vcjoin": [".vcjoin", ".vcjoin 123456789012345678"],
    "vcmusic": [".vcmusic lofi hip hop radio", ".vcmusic 123456789012345678 nujabes"],
    "vcleave": [".vcleave"],
    "vmsg": [".vmsg short notification chime", ".vmsg https://example.com/clip.mp3"],
    "vcvideo": [".vcvideo https://youtu.be/dQw4w9WgXcQ"],
    "minfo": [".minfo kavinsky nightcall"],
    "mqueue": [".mqueue"],
    "mstop": [".mstop"],
    "skip": [".skip"],
    "like": [".like music https://youtu.be/dQw4w9WgXcQ", ".like last"],
    "mlike": [".mlike daft punk instant crush"],
    "vlike": [".vlike https://youtu.be/dQw4w9WgXcQ"],
    "liked": [".liked", ".liked music", ".liked search synth"],
    "mliked": [".mliked 1"],
    "vliked": [".vliked 1"],
    # Video & Extract
    "vdl": [".vdl https://youtu.be/dQw4w9WgXcQ", ".vdl funny cat clip"],
    "vsearch": [".vsearch blender open movie", ".vsearch bil:animation"],
    "vs": [".vs 1", ".vs 1 2", ".vs n"],
    "vq": [".vq show", ".vq set 720p"],
    "extract": [".extract https://example.com/watch", ".extract dl 1", ".extract raw 1"],
    "xdl": [".xdl 1", ".xdl 1 2"],
    # Utility, Stickers, Emojis & Core Cogs
    "afk": [".afk on Coding right now", ".afk status", ".afk off"],
    "snipe": [".snipe", ".snipe 2", ".snipe on"],
    "autoreply": [".autoreply add ping => pong", ".autoreply list", ".autoreply remove ping"],
    "suser": [".suser all alex", ".suser this ryu", ".suser 123456789012345678 bob"],
    "donate": [".donate"],
    "add sticker": [".add sticker"],
    "c": [".c", ".c GamingServer"],
    "sticker": [".sticker thumbsup"],
    "e": [".e kekw", ".e 3"],
    "efind": [".efind", ".efind 5"],
    "elist": [".elist 1", ".elist 2"],
    "esearch": [".esearch frog", ".esearch pepe"],
    "cog": [".cog list", ".cog info c-recon", ".cog reload all"],
    "save": [".save important config snippet", ".save"],
    "saved": [".saved", ".saved search token", ".saved del 4"],
    "hello": [".hello", ".hello stormgod"],
    # Modular Tools
    "ascii": [".ascii STORMGOD"],
    "mock": [".mock this is totally fine"],
    "spoiler": [".spoiler secret message", ".spoiler word hello there"],
    "embed": [".embed Status Report | All nodes healthy | STORMGOD"],
    "crypto": [".crypto btc", ".crypto sol eur"],
    "stock": [".stock NVDA", ".stock AAPL"],
    "weather": [".weather Tokyo", ".weather London"],
    "define": [".define obfuscate"],
    "tz": [".tz now UTC to PST", ".tz 14:30 EST to JST"],
    "github": [".github rayzien/STORMGOD"],
    "reddit": [".reddit python top", ".reddit selfhosted hot"],
    "movie": [".movie Blade Runner 2049"],
    "tv": [".tv Mr Robot"],
    "anime": [".anime Cyberpunk Edgerunners"],
    "manga": [".manga Berserk"],
    "rp": [".rp playing STORMGOD CLI", ".rp clear"],
    "playing": [".playing Visual Studio Code | Writing Python"],
    "streaming": [".streaming Live Coding | https://twitch.tv/monstercat"],
    "listening": [".listening Synthwave FM"],
    "watching": [".watching Server Logs"],
    "av": [".av", ".av 123456789012345678", ".av @username"],
    "banner": [".banner", ".banner 123456789012345678"],
    "srvicon": [".srvicon", ".srvicon 123456789012345678"],
    "saveprofile": [".saveprofile 123456789012345678 dev contact"],
    "trackprofile": [".trackprofile 123456789012345678", ".trackprofile list", ".trackprofile changes"],
    "macro": [".macro add brb => Be right back!", ".macro list", ".macro del brb"],
    "autoreact": [".autoreact add deploy => rocket", ".autoreact list"],
    "firstmsg": [".firstmsg", ".firstmsg 123456789012345678"],
    "ghostping": [".ghostping list", ".ghostping clear"],
    "typing": [".typing on", ".typing off", ".typing hide on"],
    "exportchat": [".exportchat 50 txt", ".exportchat 100 json"],
    "translate": [".translate es Hello friend!", ".translate auto on"],
    "transcribe": [".transcribe", ".transcribe https://example.com/voice.ogg"],
    "srvbackup": [".srvbackup"],
    "mutuals": [".mutuals 123456789012345678"],
    "perms": [".perms", ".perms 123456789012345678 987654321098765432"],
    "hiddenchannels": [".hiddenchannels", ".hiddenchannels 123456789012345678"],
    "roles": [".roles", ".roles 123456789012345678"],
    "steal": [".steal <:kek:123456789012345678>", ".steal <:kek:123456789012345678> 987654321098765432 newname"],
    "srvbanner": [".srvbanner", ".srvbanner 123456789012345678"],
    "vctrack": [".vctrack add 123456789012345678", ".vctrack list", ".vctrack log"],
    "acttrack": [".acttrack add 123456789012345678", ".acttrack list", ".acttrack log"],
    "botdetect": [".botdetect", ".botdetect 123456789012345678"],
    "webhookinfo": [".webhookinfo https://discord.com/api/webhooks/123456/token"],
    "inviteinfo": [".inviteinfo discord-developers", ".inviteinfo https://discord.gg/python"],
    "calc": [".calc (12 * 4) + sqrt(144)"],
    "run": [".run py print(2 ** 16)", ".run js console.log(Date.now())"],
    "jsonfmt": ['.jsonfmt {"name":"stormgod","safe":true}'],
    "regex": [".regex \\d{3}-\\d{4} | Call 555-1234 today"],
    "passgen": [".passgen 24"],
    "todo": [".todo add Rotate API keys", ".todo list", ".todo done 1"],
    "habit": [".habit list", ".habit log workout"],
    "pomo": [".pomo 25", ".pomo status", ".pomo stop"],
    "clip": [".clip set Hello clipboard", ".clip get"],
    "sysstats": [".sysstats"],
    "speedtest": [".speedtest"],
    "upload": [".upload report.txt"],
    "note": [".note add servers Check gateway snapshot", ".note search gateway", ".note list"],
    # OSINT
    "snowflake": [".snowflake 123456789012345678"],
    "userhist": [".userhist 123456789012345678"],
    "heatmap": [".heatmap 123456789012345678", ".heatmap 123456789012345678 987654321098765432"],
    "badges": [".badges 123456789012345678"],
    "inviteresolve": [".inviteresolve python", ".inviteresolve https://discord.gg/python"],
    "usercheck": [".usercheck torvalds"],
    "ghcommits": [".ghcommits torvalds"],
    "gravatar": [".gravatar user@example.com"],
    "steam": [".steam gabelogannewell", ".steam 76561197960287930"],
    "exif": [".exif https://example.com/photo.jpg", ".exif (or reply to image)"],
    "revimg": [".revimg https://example.com/image.png", ".revimg (or reply to image)"],
    "wayback": [".wayback https://discord.com"],
    "gistsearch": [".gistsearch user:rayzien", ".gistsearch discum gateway"],
    "dns": [".dns example.com", ".dns example.com MX"],
    "whois": [".whois example.com", ".whois 8.8.8.8"],
    "crt": [".crt example.com"],
    "headers": [".headers https://example.com"],
    "asn": [".asn 8.8.8.8", ".asn cloudflare.com"],
    "redirect": [".redirect https://bit.ly/3example"],
}


def _ascii_clean(text):
    s = str(text or "")
    s = s.replace("\u2014", "-").replace("\u2013", "-").replace("\u2018", "'").replace("\u2019", "'")
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2192", "->")
    return "".join(ch if ord(ch) < 128 else " " for ch in s).strip()


def _apply_prefix(text, prefix):
    p = str(prefix or ".")
    return _PREFIX_TOKEN_RE.sub(p, _ascii_clean(text))


def _normalize_category_label(raw_cat, cog_name=""):
    c = str(raw_cat or "").strip().lower()
    cn = str(cog_name or "").strip().lower()
    if c == "osint" or cn.startswith("c-osint-"):
        return "OSINT"
    if c in ("modular", "text", "lookups", "presence", "profile", "macros", "chat", "recon", "productivity") or (cn.startswith("c-") and not cn.startswith("c-osint-")):
        return "MODULAR TOOLS"
    if c in ("sticker", "emoji"):
        return "EMOJI & STICKER"
    if c in ("music",):
        return "MUSIC"
    if c in ("video", "extract"):
        return "VIDEO"
    if c in ("utility", "suser"):
        return "UTILITY"
    if c in ("cogs", "saved", "example"):
        return "COGS"
    if c in ("likes",):
        return "MUSIC"
    return "CORE"


def get_commands_reference(prefix="."):
    """Builds a unified searchable reference of all built-in and plug-and-play cog commands with examples."""
    prefix = (str(prefix or ".").strip()[:3]) or "."
    entries_by_name = {}

    # 1. Core built-in documentation from COMMANDS_DOC
    for cat_key, cat in COMMANDS_DOC.items():
        cat_label = _normalize_category_label(cat_key)
        for raw_cmd_key, pair in (cat.get("commands") or {}).items():
            desc, usage = pair[0], pair[1]
            parts = [p.strip().lower() for p in str(raw_cmd_key).split("/") if p.strip()]
            primary = parts[0] if parts else str(raw_cmd_key).strip().lower()
            aliases = list(_BUILTIN_ALIASES.get(primary, []))
            for extra in parts[1:]:
                if extra not in aliases:
                    aliases.append(extra)
            raw_examples = COMMAND_EXAMPLES.get(primary) or [usage]
            entries_by_name[primary] = {
                "name": primary,
                "aliases": aliases,
                "category": cat_label,
                "source": "built-in",
                "cog": "",
                "cog_status": "BUILT-IN",
                "owner_only": primary in _BUILTIN_OWNER_ONLY,
                "desc": _ascii_clean(desc),
                "usage": _apply_prefix(usage, prefix),
                "examples": [_apply_prefix(ex, prefix) for ex in raw_examples],
            }

    # 2. Merge plug-and-play commands from CogManager (bootstrapped live)
    try:
        from cog_manager import get_cog_manager
        mgr = get_cog_manager()
        mgr.bootstrap()
        status_map = {c["name"]: c["status"] for c in mgr.list_status()}
        seen_cog_entries = {}
        with mgr._lock:
            for entry in mgr._commands.values():
                seen_cog_entries[entry.name] = entry
        for cname, entry in sorted(seen_cog_entries.items()):
            cog_status = status_map.get(entry.cog_name, "LOADED")
            cat_label = _normalize_category_label(entry.category or entry.cog_name, cog_name=entry.cog_name)
            raw_examples = COMMAND_EXAMPLES.get(cname) or [entry.usage or f".{cname}"]
            if cname in entries_by_name:
                existing = entries_by_name[cname]
                for al in entry.aliases:
                    if al not in existing["aliases"]:
                        existing["aliases"].append(al)
                existing["cog"] = entry.cog_name
                existing["source"] = f"cog:{entry.cog_name}"
                existing["cog_status"] = cog_status
                existing["owner_only"] = bool(existing["owner_only"] or entry.owner_only)
                continue
            entries_by_name[cname] = {
                "name": cname,
                "aliases": list(entry.aliases),
                "category": cat_label,
                "source": f"cog:{entry.cog_name}",
                "cog": entry.cog_name,
                "cog_status": cog_status,
                "owner_only": bool(entry.owner_only),
                "desc": _ascii_clean(entry.desc),
                "usage": _apply_prefix(entry.usage or f".{cname}", prefix),
                "examples": [_apply_prefix(ex, prefix) for ex in raw_examples],
            }
    except Exception:
        pass

    cat_order = [
        "CORE",
        "MUSIC",
        "VIDEO",
        "UTILITY",
        "EMOJI & STICKER",
        "COGS",
        "MODULAR TOOLS",
        "OSINT",
    ]
    commands_list = sorted(
        entries_by_name.values(),
        key=lambda c: (cat_order.index(c["category"]) if c["category"] in cat_order else 99, c["name"]),
    )
    categories = [cat for cat in cat_order if any(c["category"] == cat for c in commands_list)]
    return {
        "ok": True,
        "prefix": prefix,
        "total": len(commands_list),
        "categories": categories,
        "commands": commands_list,
    }
