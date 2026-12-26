"""
cog_manager.py — Plug-and-Play Cog / Plugin System Manager for STORM GOD.

Drop any .py file into ./cogs/ and load, unload, reload, enable, or disable it
live in chat with `.cog` — no edits to core router files required.

Minimal cog contract:
    COG = {
        "name": "mycog",
        "version": "1.0.0",
        "author": "you",
        "description": "What this cog does",
        "category": "mycog",          # optional help category
        "enabled": True,              # optional default
    }

    def handle_hello(ctx):
        return ["Hello world!"], "HELLO", "Hello world!"

    def setup(registry):
        registry.register_command("hello", handle_hello, aliases=["hi"], desc="Say hi.", usage=".hello")
        # registry.register_hook("on_message", my_listener)

    def teardown(registry):  # optional
        pass

Alternatively, export a simple dict:
    COMMANDS = {"hello": handle_hello}
"""
import importlib.util
import os
import re
import sys
import threading
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from utils import read_config, write_config

COGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cogs")
_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_\-]{0,48}$")


@dataclass
class CogContext:
    cmd: str
    args: List[str]
    content: str
    prefix: str
    state: Dict[str, Any]
    token: str
    channel_id: str
    author_id: str
    author_name: str
    guild_id: Optional[str]
    bot: Any
    update_state: Callable
    message: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CommandEntry:
    name: str
    cog_name: str
    handler: Callable
    aliases: List[str] = field(default_factory=list)
    desc: str = ""
    usage: str = ""
    owner_only: bool = False
    category: str = ""


class CogRegistry:
    """Scoped registration handle handed to a cog's setup() function."""

    def __init__(self, manager: "CogManager", cog_name: str):
        self._manager = manager
        self.cog_name = cog_name
        self.commands: List[str] = []
        self.aliases: List[str] = []
        self.hooks: List[tuple] = []

    def register_command(self, name, handler, aliases=None, desc="", usage="", owner_only=False, category=""):
        cmd_name = str(name).strip().lower()
        alias_list = [str(a).strip().lower() for a in (aliases or []) if str(a).strip()]
        entry = CommandEntry(
            name=cmd_name,
            cog_name=self.cog_name,
            handler=handler,
            aliases=alias_list,
            desc=desc or f"Command from {self.cog_name} cog.",
            usage=usage or f".{cmd_name}",
            owner_only=bool(owner_only),
            category=str(category or "").strip().lower(),
        )
        self._manager._register_command(entry)
        self.commands.append(cmd_name)
        self.aliases.extend(alias_list)

    def register_hook(self, event_name, handler):
        ev = str(event_name).strip().lower()
        self._manager._register_hook(ev, self.cog_name, handler)
        self.hooks.append((ev, handler))

    def get_config(self, key, default=""):
        return read_config().get(key, default)

    def set_config(self, key, value):
        write_config({key: str(value)})


class CogManager:
    """Thread-safe plug-and-play cog loader, registry, and hook dispatcher."""

    def __init__(self, cogs_dir=COGS_DIR):
        self.cogs_dir = cogs_dir
        os.makedirs(self.cogs_dir, exist_ok=True)
        self._lock = threading.RLock()
        self._loaded: Dict[str, Dict[str, Any]] = {}   # cog_name -> info dict
        self._commands: Dict[str, CommandEntry] = {}  # cmd_or_alias -> CommandEntry
        self._hooks: Dict[str, List[tuple]] = {}      # event_name -> [(cog_name, fn), ...]
        self._errors: Dict[str, str] = {}             # cog_name -> last error string
        self._bootstrapped = False

    def _get_disabled_set(self):
        raw = read_config().get("disabled_cogs", "")
        return {p.strip().lower() for p in raw.split(",") if p.strip()}

    def _save_disabled_set(self, disabled_set):
        write_config({"disabled_cogs": ",".join(sorted(disabled_set))})

    def _register_command(self, entry: CommandEntry):
        self._commands[entry.name] = entry
        for alias in entry.aliases:
            self._commands[alias] = entry

    def _register_hook(self, event_name: str, cog_name: str, handler: Callable):
        self._hooks.setdefault(event_name, []).append((cog_name, handler))

    def discover(self) -> List[str]:
        """Returns sorted list of cog names found in cogs/ (ignoring _*.py)."""
        os.makedirs(self.cogs_dir, exist_ok=True)
        names = []
        for fname in sorted(os.listdir(self.cogs_dir)):
            if not fname.endswith(".py") or fname.startswith("_"):
                continue
            stem = fname[:-3]
            if _SAFE_NAME_RE.match(stem):
                names.append(stem.lower())
        return names

    def _cog_file(self, name: str) -> Optional[str]:
        if not name or not _SAFE_NAME_RE.match(name):
            return None
        target = name.lower()
        for fname in os.listdir(self.cogs_dir):
            if fname.endswith(".py") and not fname.startswith("_"):
                if fname[:-3].lower() == target:
                    return os.path.join(self.cogs_dir, fname)
        return None

    def bootstrap(self):
        """Auto-loads all discovered enabled cogs once at startup."""
        with self._lock:
            if self._bootstrapped:
                return
            self._bootstrapped = True
            disabled = self._get_disabled_set()
            for name in self.discover():
                if name in disabled or name in self._loaded:
                    continue
                self.load_cog(name, respect_default_enabled=True)

    def load_cog(self, name: str, respect_default_enabled: bool = False):
        """Loads (or reloads if already loaded) a cog from cogs/<name>.py."""
        key = (name or "").strip().lower()
        if not _SAFE_NAME_RE.match(key):
            return False, f"Invalid cog name '{name}'."

        with self._lock:
            filepath = self._cog_file(key)
            if not filepath:
                return False, f"Cog file not found in cogs/ for '{key}'."

            if key in self._loaded:
                self.unload_cog(key)

            mod_name = f"stormgod_cog_{key}"
            try:
                spec = importlib.util.spec_from_file_location(mod_name, filepath)
                if not spec or not spec.loader:
                    raise ImportError(f"Could not create module spec for {filepath}")
                module = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = module
                spec.loader.exec_module(module)

                meta = dict(getattr(module, "COG", {}) or {})
                meta.setdefault("name", key)
                meta.setdefault("version", "1.0.0")
                meta.setdefault("author", "community")
                meta.setdefault("description", "Custom STORM GOD cog")
                meta.setdefault("enabled", True)

                if respect_default_enabled and meta.get("enabled") is False:
                    sys.modules.pop(mod_name, None)
                    self._errors.pop(key, None)
                    return False, f"Cog '{key}' defaults to disabled (use .cog enable {key})."

                registry = CogRegistry(self, key)
                if callable(getattr(module, "setup", None)):
                    module.setup(registry)
                elif isinstance(getattr(module, "COMMANDS", None), dict):
                    meta_cmds = meta.get("commands", {})
                    for cmd_name, handler in module.COMMANDS.items():
                        desc, usage = "", ""
                        if cmd_name in meta_cmds and isinstance(meta_cmds[cmd_name], (tuple, list)):
                            desc = meta_cmds[cmd_name][0]
                            usage = meta_cmds[cmd_name][1] if len(meta_cmds[cmd_name]) > 1 else ""
                        registry.register_command(cmd_name, handler, desc=desc, usage=usage)
                else:
                    raise ValueError("Cog must define setup(registry) or COMMANDS dict.")

                self._loaded[key] = {
                    "name": key,
                    "path": filepath,
                    "module": module,
                    "mod_name": mod_name,
                    "registry": registry,
                    "meta": meta,
                }
                self._errors.pop(key, None)
                return True, f"Loaded cog '{key}' v{meta['version']} ({len(registry.commands)} cmd(s), {len(registry.hooks)} hook(s))."
            except Exception as e:
                sys.modules.pop(mod_name, None)
                err = f"{type(e).__name__}: {e}"
                self._errors[key] = err
                traceback.print_exc()
                return False, f"Failed to load '{key}': {err}"

    def unload_cog(self, name: str):
        key = (name or "").strip().lower()
        with self._lock:
            info = self._loaded.pop(key, None)
            if not info:
                return False, f"Cog '{key}' is not currently loaded."

            module = info["module"]
            registry = info["registry"]
            if callable(getattr(module, "teardown", None)):
                try:
                    module.teardown(registry)
                except Exception as e:
                    print(f"[COG MANAGER] teardown error in '{key}': {e}")

            # Remove all commands & aliases belonging to this cog
            to_remove = [k for k, entry in self._commands.items() if entry.cog_name == key]
            for k in to_remove:
                self._commands.pop(k, None)

            # Remove all hooks belonging to this cog
            for ev in list(self._hooks.keys()):
                self._hooks[ev] = [(cn, fn) for cn, fn in self._hooks[ev] if cn != key]
                if not self._hooks[ev]:
                    self._hooks.pop(ev, None)

            sys.modules.pop(info["mod_name"], None)
            return True, f"Unloaded cog '{key}' ({len(registry.commands)} cmd(s) removed)."

    def reload_cog(self, name: str):
        key = (name or "").strip().lower()
        with self._lock:
            if key in self._loaded:
                self.unload_cog(key)
            return self.load_cog(key, respect_default_enabled=False)

    def reload_all(self):
        with self._lock:
            disabled = self._get_disabled_set()
            for key in list(self._loaded.keys()):
                self.unload_cog(key)
            loaded_ok, failed, skipped = [], [], []
            for name in self.discover():
                if name in disabled:
                    skipped.append(name)
                    continue
                ok, msg = self.load_cog(name, respect_default_enabled=False)
                if ok:
                    loaded_ok.append(name)
                else:
                    failed.append((name, msg))
            return loaded_ok, failed, skipped

    def enable_cog(self, name: str):
        key = (name or "").strip().lower()
        if not _SAFE_NAME_RE.match(key):
            return False, f"Invalid cog name '{name}'."
        disabled = self._get_disabled_set()
        disabled.discard(key)
        self._save_disabled_set(disabled)
        return self.load_cog(key, respect_default_enabled=False)

    def disable_cog(self, name: str):
        key = (name or "").strip().lower()
        if not _SAFE_NAME_RE.match(key):
            return False, f"Invalid cog name '{name}'."
        disabled = self._get_disabled_set()
        disabled.add(key)
        self._save_disabled_set(disabled)
        if key in self._loaded:
            self.unload_cog(key)
        return True, f"Disabled cog '{key}' (saved to config)."

    def create_cog_template(self, name: str):
        key = (name or "").strip().lower()
        if not _SAFE_NAME_RE.match(key):
            return False, f"Invalid cog name '{name}'. Use letters, numbers, underscores or hyphens."
        filepath = os.path.join(self.cogs_dir, f"{key}.py")
        if os.path.exists(filepath):
            return False, f"Cog '{key}' already exists at cogs/{key}.py."

        template = f'''"""
cogs/{key}.py — Custom plug-and-play cog for STORM GOD.
Edit this file and run `.cog reload {key}` in chat to apply changes live!
"""

COG = {{
    "name": "{key}",
    "version": "1.0.0",
    "author": "custom",
    "description": "Custom plug-and-play cog: {key}",
    "enabled": True,
}}


def handle_{key.replace("-", "_")}(ctx):
    arg_text = " ".join(ctx.args[1:]).strip() or ctx.author_name
    lines = [
        f"Cog: {key}",
        "──────────────────────────────────────────",
        f"Hello, {{arg_text}}!",
        f"Edit cogs/{key}.py and run {{ctx.prefix}}cog reload {key}",
    ]
    text_msg = f"**[{key.upper()}]** Hello, **{{arg_text}}**! Edit `cogs/{key}.py` to customize."
    return lines, "{key.upper()} COG", text_msg


def setup(registry):
    registry.register_command(
        "{key}",
        handle_{key.replace("-", "_")},
        desc="Custom command from {key} cog.",
        usage=".{key} [text]",
    )
'''
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(template)
        ok, load_msg = self.load_cog(key, respect_default_enabled=False)
        if ok:
            return True, f"Created cogs/{key}.py and loaded it! Try .{key}"
        return False, f"Created cogs/{key}.py, but load failed: {load_msg}"

    def get_command_entry(self, cmd: str) -> Optional[CommandEntry]:
        self.bootstrap()
        with self._lock:
            return self._commands.get((cmd or "").strip().lower())

    def set_category_enabled(self, names: List[str], enabled: bool):
        results = []
        clean_names = []
        for raw_name in (names or []):
            key = (raw_name or "").strip().lower()
            if _SAFE_NAME_RE.match(key):
                clean_names.append(key)
            else:
                results.append({"name": str(raw_name), "ok": False, "msg": f"Invalid cog name '{raw_name}'."})
        if not clean_names:
            return results
        with self._lock:
            disabled = self._get_disabled_set()
            if enabled:
                disabled.difference_update(clean_names)
            else:
                disabled.update(clean_names)
            self._save_disabled_set(disabled)
            for key in clean_names:
                if enabled:
                    ok, msg = self.load_cog(key, respect_default_enabled=False)
                else:
                    if key in self._loaded:
                        self.unload_cog(key)
                    ok, msg = True, f"Disabled cog '{key}' (saved to config)."
                results.append({"name": key, "ok": bool(ok), "msg": msg})
        return results

    def dispatch_command(self, cmd: str, ctx: CogContext):
        """Returns (found: bool, result)."""
        self.bootstrap()
        with self._lock:
            entry = self._commands.get((cmd or "").lower())
        if not entry:
            return False, None
        try:
            return True, entry.handler(ctx)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            print(f"[COG MANAGER] Command '{cmd}' in cog '{entry.cog_name}' crashed: {err}")
            traceback.print_exc()
            lines = [
                f"Cog Error: {entry.cog_name}",
                "──────────────────────────────────────────",
                f"Command: {ctx.prefix}{cmd}",
                f"Error: {err[:52]}",
            ]
            return True, (lines, "COG ERROR", f"[ERR] Error in cog `{entry.cog_name}` (`{ctx.prefix}{cmd}`): `{err}`")

    def emit_hook(self, event_name: str, *args, **kwargs):
        self.bootstrap()
        with self._lock:
            listeners = list(self._hooks.get((event_name or "").lower(), []))
        for cog_name, fn in listeners:
            try:
                fn(*args, **kwargs)
            except Exception as e:
                print(f"[COG MANAGER] Hook '{event_name}' in '{cog_name}' error: {e}")

    def list_status(self) -> List[Dict[str, Any]]:
        self.bootstrap()
        with self._lock:
            disabled = self._get_disabled_set()
            result = []
            for name in self.discover():
                inferred_cat = "osint" if name.startswith("c-osint-") else ("modular" if name.startswith("c-") else "core")
                if name in self._loaded:
                    info = self._loaded[name]
                    meta = info["meta"]
                    reg = info["registry"]
                    result.append({
                        "name": name,
                        "category": str(meta.get("category") or inferred_cat).lower(),
                        "status": "LOADED",
                        "version": meta.get("version", "1.0.0"),
                        "author": meta.get("author", "community"),
                        "description": meta.get("description", ""),
                        "commands": list(reg.commands),
                        "aliases": list(reg.aliases),
                        "hooks": [h[0] for h in reg.hooks],
                        "error": "",
                    })
                elif name in disabled:
                    result.append({
                        "name": name,
                        "category": inferred_cat,
                        "status": "DISABLED",
                        "version": "-",
                        "author": "-",
                        "description": "Disabled in config",
                        "commands": [],
                        "aliases": [],
                        "hooks": [],
                        "error": "",
                    })
                elif name in self._errors:
                    result.append({
                        "name": name,
                        "category": inferred_cat,
                        "status": "ERROR",
                        "version": "-",
                        "author": "-",
                        "description": "",
                        "commands": [],
                        "aliases": [],
                        "hooks": [],
                        "error": self._errors[name],
                    })
                else:
                    result.append({
                        "name": name,
                        "category": inferred_cat,
                        "status": "UNLOADED",
                        "version": "-",
                        "author": "-",
                        "description": "Not loaded",
                        "commands": [],
                        "aliases": [],
                        "hooks": [],
                        "error": "",
                    })
            return result

    def get_help_categories(self) -> Dict[str, Dict[str, Any]]:
        """Exports loaded cog commands in COMMANDS_DOC format for .help."""
        self.bootstrap()
        cats = {}
        with self._lock:
            if not self._loaded:
                return cats
            for name, info in sorted(self._loaded.items()):
                reg = info["registry"]
                if not reg.commands:
                    continue
                meta = info["meta"]
                cmds = {}
                for cmd_name in reg.commands:
                    entry = self._commands.get(cmd_name)
                    if entry:
                        label = cmd_name
                        if entry.aliases:
                            label = f"{cmd_name} / {' / '.join(entry.aliases[:2])}"
                        cmds[label] = (entry.desc, entry.usage)
                cats[name] = {
                    "title": f"COG: {name.upper()}",
                    "tag": f"[{name.upper()}]",
                    "icon": "[COG]",
                    "description": meta.get("description", f"Plug-and-play cog ({name})"),
                    "commands": cmds,
                }
        return cats


# Global singleton
_MANAGER = CogManager()


def get_cog_manager() -> CogManager:
    return _MANAGER


def handle_cog_command(bot, token, channel_id, args, state, author_id):
    """
    Text Command: .cog [list | info <name> | load <name> | unload <name> |
                        reload [name|all] | enable <name> | disable <name> |
                        create <name> | help]
    Aliases: .cogs, .plugin, .plugins
    """
    prefix = state.get("prefix", ".")
    mgr = get_cog_manager()
    sub = args[1].lower() if len(args) > 1 else "list"

    if sub in ("help", "guide"):
        lines = [
            "PLUG-AND-PLAY COG MANAGER",
            "------------------------------------------",
            f"  {prefix}cog list              - Show all cogs & status",
            f"  {prefix}cog info <name>       - Inspect cog details",
            f"  {prefix}cog load <name>       - Load a cog live",
            f"  {prefix}cog unload <name>     - Unload a cog live",
            f"  {prefix}cog reload [name|all] - Hot-reload cog(s)",
            f"  {prefix}cog enable <name>     - Enable & persist",
            f"  {prefix}cog disable <name>    - Disable & persist",
            f"  {prefix}cog create <name>     - Scaffold new cog",
            "------------------------------------------",
            "Drop any .py cog into cogs/ and run .cog reload all",
        ]
        return lines, "COG MANAGER GUIDE", ""

    if sub in ("list", "ls", "status"):
        statuses = mgr.list_status()
        if not statuses:
            lines = [
                "No cogs found in cogs/ folder.",
                f"Create one: {prefix}cog create mycog",
            ]
            return lines, "COG MANAGER", f"No cogs found. Run `{prefix}cog create <name>` to scaffold one."

        lines = [
            f"Discovered Cogs: {len(statuses)} | Dir: cogs/",
            "------------------------------------------",
        ]
        text_lines = [f"[STORM GOD COGS ({len(statuses)})]"]
        for c in statuses:
            cmd_preview = ", ".join(f"{prefix}{x}" for x in c["commands"][:4]) or "-"
            if len(c["commands"]) > 4:
                cmd_preview += f" +{len(c['commands']) - 4}"
            lines.append(f"[{c['status']:<8}] {c['name']} v{c['version']}")
            lines.append(f"           Cmds: {cmd_preview}")
            if c["error"]:
                lines.append(f"           Err: {c['error'][:44]}")
            badge = "[OK]" if c["status"] == "LOADED" else ("[OFF]" if c["status"] == "DISABLED" else "[ERR]")
            text_lines.append(f"{badge} `{c['name']}` ({c['status']} v{c['version']}) - {cmd_preview}")
            if c["error"]:
                text_lines.append(f"   -> Error: `{c['error']}`")

        lines.append("------------------------------------------")
        lines.append(f"Manage: {prefix}cog reload all | {prefix}cog create <name>")
        return lines, "COG MANAGER", "\n".join(text_lines)

    if sub == "info":
        if len(args) < 3:
            return [f"Usage: {prefix}cog info <name>"], "COG INFO", f"Usage: `{prefix}cog info <name>`"
        target = args[2].lower()
        found = next((c for c in mgr.list_status() if c["name"] == target), None)
        if not found:
            return [f"Cog '{target}' not found in cogs/."], "COG NOT FOUND", f"[ERR] Cog `{target}` not found."
        lines = [
            f"Name: {found['name']} | Status: {found['status']}",
            f"Version: {found['version']} | Author: {found['author']}",
            "------------------------------------------",
            f"Desc: {found['description'][:46] or '-'}",
            f"Commands: {', '.join(prefix + x for x in found['commands']) or '-'}",
            f"Aliases: {', '.join(prefix + x for x in found['aliases']) or '-'}",
            f"Hooks: {', '.join(found['hooks']) or '-'}",
        ]
        if found["error"]:
            lines.append(f"Error: {found['error'][:48]}")
        return lines, f"COG INFO: {found['name'].upper()}", ""

    if sub == "reload":
        target = args[2].lower() if len(args) > 2 else "all"
        if target in ("all", "*"):
            ok_list, failed, skipped = mgr.reload_all()
            lines = [
                "RELOAD ALL COGS",
                "------------------------------------------",
                f"Loaded: {len(ok_list)} ({', '.join(ok_list) or 'none'})",
                f"Skipped (disabled): {len(skipped)} ({', '.join(skipped) or 'none'})",
                f"Failed: {len(failed)}",
            ]
            for nm, err in failed[:4]:
                lines.append(f"  ! {nm}: {err[:42]}")
            return lines, "COGS RELOADED", ""
        ok, msg = mgr.reload_cog(target)
        return [msg], "COG RELOADED" if ok else "COG RELOAD FAILED", msg

    if sub in ("load", "unload", "enable", "disable", "create"):
        if len(args) < 3:
            return [f"Usage: {prefix}cog {sub} <name>"], "COG USAGE", f"Usage: `{prefix}cog {sub} <name>`"
        target = args[2]
        if sub == "load":
            ok, msg = mgr.load_cog(target, respect_default_enabled=False)
        elif sub == "unload":
            ok, msg = mgr.unload_cog(target)
        elif sub == "enable":
            ok, msg = mgr.enable_cog(target)
        elif sub == "disable":
            ok, msg = mgr.disable_cog(target)
        else:
            ok, msg = mgr.create_cog_template(target)
        return [msg], f"COG {sub.upper()}" if ok else f"COG {sub.upper()} FAILED", ""

    return (
        [f"Unknown subcommand '{sub}'.", f"Run {prefix}cog help for usage."],
        "COG MANAGER",
        f"Unknown subcommand `{sub}`. Try `{prefix}cog help`.",
    )
