"""
cogs/example.py — Starter template showing how to build a STORM GOD cog.
Disabled by default; enable live anytime with `.cog enable example`.
"""

COG = {
    "name": "example",
    "version": "1.0.0",
    "author": "rayzien",
    "description": "Sample plug-and-play cog template (enable with .cog enable example)",
    "enabled": False,
}


def handle_hello(ctx):
    target = " ".join(ctx.args[1:]).strip() or ctx.author_name
    lines = [
        f"Hello, {target}!",
        "──────────────────────────────────────────",
        "This response came from cogs/example.py",
        f"Hot-reload anytime: {ctx.prefix}cog reload example",
    ]
    return lines, "EXAMPLE COG", f"🧩 Hello, **{target}**! (from `cogs/example.py`)"


def setup(registry):
    registry.register_command(
        "hello",
        handle_hello,
        desc="Sample command from the example cog.",
        usage=".hello [name]",
    )
