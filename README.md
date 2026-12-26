<div align="center">

<img src="assets/app_icon.png" alt="Project Storm God App Icon" width="140" />

# PROJECT STORM GOD v4.0.0

**Modular Discord Utility, OSINT, Automation, and Media Engine**

[![Python Version](https://img.shields.io/badge/Python-3.10%2B-blue.svg?style=for-the-badge&logo=python)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)
[![Developed By](https://img.shields.io/badge/Developer-rayzien-00F3FF.svg?style=for-the-badge&logo=github)](https://github.com/rayzien)

*A modular Discord utility, OSINT, and media framework with pure-ASCII animated terminal replies, plug-and-play cogs, Always-Awake cloud resilience, Saved & Tracked User Profiles Vault, and optional Supabase cloud persistence.*

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/rayzien/STORMGOD)

</div>

---

## Core Capabilities

1. **Pure-ASCII Terminal Output & Text Animations**
   - Every command renders clean pure-ASCII framed terminal output with real-time in-place text edit animations (`commands/ascii_ui.py`), with zero image-card dependencies or emoji clutter.
2. **Always-Awake Systems (`awake_engine.py` & `.awake`)**
   - Keeps Render Web Services, Discord Gateway sockets, Supabase (`ping_health`), and local Windows hosts continuously responsive via SSRF-hardened self-pings, 30s Gateway watchdog healing, and `.github/workflows/keep_awake.yml`.
3. **Media Downloader, Extractor, Voice Messages & VC E2EE**
   - Music & video downloads via `yt-dlp` + SoundCloud/site fallbacks (`.mdl`, `.vdl`, `.msearch`, `.vsearch`, `.extract`, `.xdl`), native Discord voice messages (`.vmsg`), and Discord Voice Gateway v8 + DAVE E2EE streaming (`.vcjoin`, `.vcmusic`, `.vcvideo`, `.mplay`).
4. **AFK Auto-Responder, Keyword Triggers, Saved Messages & Private/Public Mode**
   - Works even while Discord presence is **Online** across DMs and `@mention`/replies (`.afk`), keyword triggers (`.trigger`), message vault (`.save`/`.saved`), and instant **Private / Public** access mode switching (`.mode` & Settings/Profiles UI).
5. **Searchable Web Settings UI, Per-Cog Toggles, OSINT Category & Profile Vault**
   - Search Settings live via `#settings-search-input` (`pages/settings.html`).
   - Enable or disable entire categories (**Core**, **Utility/Recon/Productivity**, **OSINT Intelligence**) or any individual cog cleanly via `/api/cogs` -> `disabled_cogs`.
   - Bookmark and actively monitor Discord profiles from **Home User Finder** (`SAVE PROFILE` / `TRACK PROFILE`) and review recorded changes in **Profiles Vault** (`pages/profiles.html`).

---

## Modular Plug-and-Play Cogs (`cogs/`)

Every `.py` module inside `cogs/` (except `_*.py` shared helpers) hot-loads cleanly via `cog_manager.py`, obeys per-command `owner_only` checks in Public mode, and ships as its own tagged GitHub Release (`c-*`):

| Cog Release | File | Category | Commands (Highlights) | What It Does |
|---|---|---|---|---|
| [`c-text-tools`](https://github.com/rayzien/STORMGOD/releases/tag/c-text-tools) | `cogs/c-text-tools.py` | Modular | `.ascii`, `.mock`, `.spoiler`, `.embed` | ASCII banner art, mock-case converter, spoiler blocks, pure-ASCII embeds |
| [`c-lookups`](https://github.com/rayzien/STORMGOD/releases/tag/c-lookups) | `cogs/c-lookups.py` | Modular | `.crypto`, `.stock`, `.weather`, `.define`, `.tz`, `.github`, `.reddit`, `.movie`, `.tv`, `.anime`, `.manga` | Live CoinGecko, Yahoo Finance, Open-Meteo, DictionaryAPI, TZ conversion, GitHub, Reddit, TVMaze, AniList/Kitsu |
| [`c-presence`](https://github.com/rayzien/STORMGOD/releases/tag/c-presence) | `cogs/c-presence.py` | Modular | `.rp`, `.playing`, `.streaming`, `.listening`, `.watching` | Gateway OP 3 Rich Presence with buttons and timestamps (owner-only) |
| [`c-profile-tools`](https://github.com/rayzien/STORMGOD/releases/tag/c-profile-tools) | `cogs/c-profile-tools.py` | Modular | `.av`, `.banner`, `.srvicon`, `.saveprofile`, `.trackprofile` | High-res avatar/banner/icon links plus persistent Saved & Tracked User Profiles |
| [`c-macros`](https://github.com/rayzien/STORMGOD/releases/tag/c-macros) | `cogs/c-macros.py` | Modular | `.macro`, `.autoreact` | Text shortcut auto-expansion (`PATCH`) & keyword auto-reactions (`PUT`) |
| [`c-chat-utils`](https://github.com/rayzien/STORMGOD/releases/tag/c-chat-utils) | `cogs/c-chat-utils.py` | Modular | `.firstmsg`, `.ghostping`, `.typing`, `.exportchat`, `.translate`, `.transcribe`, `.srvbackup`, `.mutuals` | First message link, ghost ping log, typing spoof/hide, chat exporter, live translation, STT voice transcription, server backup, mutual finder |
| [`c-recon`](https://github.com/rayzien/STORMGOD/releases/tag/c-recon) | `cogs/c-recon.py` | Modular | `.perms`, `.hiddenchannels`, `.roles`, `.steal`, `.srvbanner`, `.vctrack`, `.botdetect`, `.webhookinfo`, `.inviteinfo`, `.acttrack` | Permissions calculator, hidden channel scanner, role hierarchy, emoji stealer, server assets, VC & activity event trackers, bot scanner, webhook/invite inspectors |
| [`c-productivity`](https://github.com/rayzien/STORMGOD/releases/tag/c-productivity) | `cogs/c-productivity.py` | Modular | `.calc`, `.run`, `.jsonfmt`, `.regex`, `.passgen`, `.todo`, `.habit`, `.pomo`, `.clip`, `.sysstats`, `.speedtest`, `.upload`, `.note` | Safe AST calculator, isolated-env Python/JS runner (owner-only), JSON/regex dev tools, passgen, SQLite todo/habit/notes, Pomodoro, clipboard, host stats, speedtest, confined uploader |
| [`c-osint-discord`](https://github.com/rayzien/STORMGOD/releases/tag/c-osint-discord) | `cogs/c-osint-discord.py` | OSINT | `.snowflake`, `.userhist`, `.heatmap`, `.badges`, `.inviteresolve` | Snowflake decoder, username/avatar history tracker, activity heatmap & TZ inference, profile flag parser, invite metadata resolver |
| [`c-osint-network`](https://github.com/rayzien/STORMGOD/releases/tag/c-osint-network) | `cogs/c-osint-network.py` | OSINT | `.dns`, `.whois` (`.iplookup`, `.domain`), `.crt`, `.headers`, `.asn`, `.redirect` | DoH DNS records, RDAP WHOIS, SSL CT subdomain search, HTTP header/stack detection, ASN/BGP geo lookup, SSRF-checked redirect tracer |
| [`c-osint-identity`](https://github.com/rayzien/STORMGOD/releases/tag/c-osint-identity) | `cogs/c-osint-identity.py` | OSINT | `.usercheck`, `.ghcommits`, `.gravatar`, `.steam` | Multi-platform username probe, GitHub public commit emails, Gravatar MD5/SHA256 lookup, SteamID converter & ban check |
| [`c-osint-media`](https://github.com/rayzien/STORMGOD/releases/tag/c-osint-media) | `cogs/c-osint-media.py` | OSINT | `.exif`, `.revimg`, `.wayback`, `.gistsearch` | Pillow EXIF inspector, Lens/Yandex/TinEye/SauceNAO links, Wayback oldest/newest snapshots, public code/gist search |
| `extract` | `cogs/extract.py` | Core | `.extract`, `.xdl` | Video URL extractor (`yt-dlp` + HTML/HLS/DASH fallback) |
| `saved` | `cogs/saved.py` | Core | `.save`, `.saved` | Saved messages archive (`storm_saved_messages` / SQLite) |
| `likes` | `cogs/likes.py` | Core | `.like`, `.mlike`, `.vlike`, `.liked` | Liked music & video bookmarks (`storm_liked_media` / SQLite) |
| `suser` | `cogs/suser.py` | Core | `.suser` (`.finduser`) | Cross-server user search & full profile lookup |
| `example` | `cogs/example.py` | Core | `.hello` | Disabled starter cog template (enable via `.cog enable example`) |

### Managing Cogs Live
- **In Chat:** `.cog list`, `.cog info <name>`, `.cog enable <name>`, `.cog disable <name>`, `.cog reload <name|all>`, `.cog create <name>`
- **In Web Settings (`/pages/settings.html`):** Use **Search Settings** (`#settings-search-input`) to filter modules, toggle categories or individual cogs live in **Modular Cogs Switchboard** and **OSINT Intelligence Category**, and customize per-cog options (`MOD_1`, `MOD_2`, `MOD_3`, `OSINT_CFG`).

---

## Quick Setup & Deployment

### 1. Prerequisites
- **Python 3.10+**
- `ffmpeg` on `PATH` (audio conversion, voice messages, and VC streaming).

### 2. Installation
```bash
git clone https://github.com/rayzien/STORMGOD.git
cd STORMGOD
pip install -r requirements.txt
```

### 3. Configuration (`.env` & Optional Supabase)
Copy `.env.example` to `.env`:
```ini
PROJECT_NAME=STORM GOD
DISCORD_TOKEN=

# Optional Supabase Cloud Sync (all tables use storm_* prefix)
USE_SUPABASE=true
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_PUBLISHABLE_KEY=your_publishable_key
SUPABASE_SECRET_KEY=your_secret_or_service_role_key
```
Apply [supabase_schema.sql](supabase_schema.sql) for Supabase (`storm_config`, `storm_saved_messages`, `storm_media_history`, `storm_liked_media`, `storm_history`). Local modular state (saved/tracked profiles, todos, habits, notes, user history) persists cleanly in `data/storm_modules.db`.

### 4. Run Locally or Deploy on Render
```bash
python main.py
```
Open `http://localhost:8085`. On Render Blueprint (`render.yaml` + `Dockerfile`), configure `SUPABASE_URL`, `SUPABASE_SECRET_KEY` (and optional `DASHBOARD_PASSWORD`), then optionally set GitHub Actions variable `RENDER_HEALTH_URL` for external `/healthz` pinging via `.github/workflows/keep_awake.yml`.

---

## Author

Built and maintained by **[rayzien](https://github.com/rayzien)**.
