<div align="center">

<img src="assets/app_icon.png" alt="Project Storm God App Icon" width="140" />

# ⚡ PROJECT STORM GOD v4.0.0

**The Ultimate Discord Utility, Automation, and Media Manager Framework**

[![Python Version](https://img.shields.io/badge/Python-3.10%2B-blue.svg?style=for-the-badge&logo=python)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)
[![Developed By](https://img.shields.io/badge/Developer-rayzien-00F3FF.svg?style=for-the-badge&logo=github)](https://github.com/rayzien)

*A lightweight but incredibly powerful Discord automation framework featuring a responsive Web UI Dashboard, Nitro-bypass emoji and sticker managers, YT-DLP music streaming, and real-time active listeners.*

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/rayzien/STORMGOD)

</div>

---

## ⚠️ STAR THIS REPOSITORY

> [!IMPORTANT]
> **⭐ STAR AND FORK THIS REPOSITORY TO SUPPORT DEVELOPMENT! ⭐**
> 
> Project Storm God is built and maintained by **[rayzien](https://github.com/rayzien)**. Please support the project by leaving a Star! It helps keep this framework alive, updated, and completely free.

---

## 🚀 SEO & WHY PROJECT STORM GOD IS THE BEST DISCORD AUTOMATION TOOL

Project Storm God is a highly advanced **Discord Automation Framework** designed to give you unprecedented control over your Discord account capabilities. Whether you're looking for a **Discord Music Bot using YT-DLP**, a way to **Use Custom Discord Emojis without Nitro**, a global **Sticker Manager**, or an **AFK Autoresponder**, Storm God does it all through an elegant, glassmorphic Web UI dashboard.

### ✨ Core Features

1. **😎 Nitro-Bypass Emoji Manager** 
   - Type `.efind` to instantly catalog every custom emoji in a server.
   - Use `.e <name>` or `.e <number>` to send custom emojis as high-quality image links anywhere—**no Discord Nitro required!**
   - Search across all your servers instantly with `.esearch`.

2. **🎨 Global Sticker Manager**
   - Easily scrape and save all custom stickers from any server using `.add sticker`.
   - Build a massive global collection (`.c`) and send stickers to any channel simply by typing `.sticker <name>`.

3. **🎵 Multi-Source Music Downloader & Player (`yt-dlp`)**
   - **Direct download (`.mdl <url or query>`)** from YouTube, SoundCloud, Bandcamp, TikTok, Instagram, X, Reddit, Twitch, Vimeo, and 1000+ `yt-dlp` sites.
   - **Real-time search (`.msearch <query>`)** with site prefixes (`yt:`, `sc:`, `bil:`, `dm:`) and playlist URLs — shows numbered pages (`1 2 3 4...`).
   - **Pagination & batch download (`.ms` / `.mn`)**: `.ms n` (next page), `.ms p` or `.mn p` (previous page), `.ms 1` or `.ms 1 2 3 4` or `.ms 1-4` (download one or multiple tracks asynchronously).
   - **Quality presets (`.mq`)**: `.mq show` lists all presets + default; `.mq set highest` switches to highest quality (`highest`, `flac`, `high` [default], `medium`, `low`).
   - Live player & voice stream helpers: `.mplay`, `.mqueue`, `.mstop`, `.skip`, `.minfo`, `.vcmusic`, and `.vcvideo`.

4. **🎬 Multi-Source Video Downloader & Web Extractor**
   - **Direct download (`.vdl <url or query>`)** from YouTube, TikTok, Instagram, X, Reddit, Twitch, Vimeo, Dailymotion, Bilibili, and 1000+ sites.
   - **Real-time search & pagination**: `.vsearch <query>`, `.vs n` / `.vs p` / `.vn p`, and `.vs 1` / `.vs 1 2 3 4` / `.vs 1-4` to download one or multiple videos.
   - **Video quality presets (`.vq`)**: `.vq show` and `.vq set highest` (`highest`/4K, `1440p`, `1080p` [default], `720p`, `480p`, `360p`, `low`).
   - **Web Video Extractor (`.extract <url>`)**: extracts downloadable & streamable video URLs from any public webpage using `yt-dlp` first with a generic HTML fallback (`<video>`, `<source>`, OpenGraph `og:video`, Twitter player cards, JSON-LD `VideoObject`, `<iframe>` embeds, and `.m3u8`/`.mpd`/`.mp4`/`.webm` links).
     - `.extract n` / `.extract p` — paginate extracted streams
     - `.extract dl <num>` (or `.xdl <num>`) — download video stream
     - `.extract audio <num>` — download audio only
     - `.extract raw <num>` — print plain direct stream URL (for VLC, mpv, or browser)

5. **🧩 Plug-and-Play Cog System Manager**
   - Drop any `.py` file into `cogs/` to extend STORM GOD with zero edits to core routing — loaded cog commands appear automatically in `.help`.
   - Manage live in chat (`.cog`, `.cogs`, `.plugin`, `.plugins`):
     - `.cog list` — show all discovered cogs and status (`LOADED` / `DISABLED` / `UNLOADED` / `ERROR`)
     - `.cog info <name>` — inspect version, author, commands, aliases, hooks, and errors
     - `.cog load <name>` / `.cog unload <name>` / `.cog reload [name|all]` — hot-reload without restarting
     - `.cog enable <name>` / `.cog disable <name>` — toggle persistently (`disabled_cogs` in `config.txt`)
     - `.cog create <name>` — scaffold a ready-to-edit cog template in `cogs/<name>.py` and load it live

6. **💾 Message Saver (SQLite Database)**
   - Built as a plug-and-play cog (`cogs/saved.py`) storing messages in `data/saved_messages.db`:
     - `.save [optional note]` — **reply to any message** to save its full content, author, attachments, embeds, timestamp, jump link, and note (duplicate-safe).
     - `.saved` / `.saved list <page>` — browse saved messages
     - `.saved <id>` / `.saved view <id>` — view full saved message content & links
     - `.saved search <query>` — search content, author, and notes
     - `.saved del <id>` / `.saved clear confirm` — delete one or all saved entries

7. **⚙️ Ultimate Utility Arsenal**
   - **User Finder (`.suser` &amp; Live Web Search)**: Search users as you type from the homepage User Finder bar across all servers, friends, and DMs by username, global display name, nickname, or User ID (including `.suser <server_id | all | this> <name>` with pagination), and inspect full profiles (banner, avatar, bio, pronouns, mutual servers, and connected accounts).
   - **Snipe (`.snipe`)**: Retrieve deleted messages instantly.
   - **AFK Mode (`.afk`)**: Set custom away messages.
   - **Keyword Auto-Responder (`.autoreply`)**: Automatically reply to specific phrases dynamically.
   
8. **🖼️ Premium Glassmorphism Help Renderer**
   - Type `.help` to generate a gorgeous, dynamically-rendered image dashboard utilizing Google Fonts and custom gradient UI cards.
   - Fully interactive Discord buttons for fast category navigation.

9. **💻 Real-Time Web Dashboard &amp; Profile Management**
   - Control your active user tokens cleanly (automatic normalization, live reload without tight retry loops), target channels, and automation loops from the Web GUI running on localhost.
   - View live Discord profile cards (animated PFP, banner/accent, About Me bio, presence status, and custom status) and update status, custom status, or bio directly from **Profiles**.

---

### 🧩 Quick Command Reference

| Category | Commands |
|---|---|
| **Music Downloader** | `.mdl <url>`, `.msearch <query>`, `.ms n`, `.ms p` / `.mn p`, `.ms 1 2 3 4` / `1-4`, `.mq show`, `.mq set highest` |
| **Video Downloader** | `.vdl <url>`, `.vsearch <query>`, `.vs n`, `.vs p` / `.vn p`, `.vs 1 2 3 4` / `1-4`, `.vq show`, `.vq set highest` |
| **Web Extractor** | `.extract <url>`, `.extract n` / `p`, `.extract dl <n>` / `.xdl <n>`, `.extract audio <n>`, `.extract raw <n>` |
| **Cog Manager** | `.cog list`, `.cog info <name>`, `.cog load/unload/reload <name>`, `.cog enable/disable <name>`, `.cog create <name>` |
| **Message Saver** | `.save [note]` *(reply)*, `.saved [list <p> \| <id> \| search <q> \| del <id> \| clear confirm]` |
| **Liked Media** | `.like [music\|video] <url/query>`, `.like last`, `.mlike`, `.vlike`, `.liked [all\|music\|video\|search <q>\|dl <id>\|del <id>]` |
| **User Finder** | `.suser <server_id \| this \| all> <name>`, `.suser n` / `p` |

> Files downloaded with `.mdl`, `.vdl`, `.ms`, `.vs`, and `.xdl` are saved under `downloads/music/` and `downloads/video/` (gitignored) and uploaded directly to chat when within Discord's file-size limit. Saved messages are stored in `data/saved_messages.db` (gitignored).

---

## 🧩 PLUG-AND-PLAY COGS

STORM GOD includes a hot-reloadable cog manager (`cog_manager.py`). Every `.py` file inside `cogs/` (except files starting with `_`) is automatically discovered and loaded on the first command/message event—no edits to `commands/__init__.py` or `help_command.py` needed.

### Included Cogs

| Cog | File | Default | Commands (Aliases) | What It Does |
|---|---|---|---|---|
| **`extract`** | `cogs/extract.py` | Enabled | `.extract` (`.vextract`, `.ext`, `.stream`), `.xdl` | Extracts downloadable/streamable video URLs from public websites via `yt-dlp` + HTML/OG/JSON-LD/HLS/DASH fallback |
| **`saved`** | `cogs/saved.py` | Enabled | `.save`, `.saved` (`.saves`, `.savedlist`) | Saves replied-to messages (text, author, attachments, embeds, jump link, note) to Supabase `storm_saved_messages` (SQLite fallback) |
| **`likes`** | `cogs/likes.py` | Enabled | `.like`, `.mlike`, `.vlike`, `.liked` (`.favs`, `.favorites`), `.mliked`, `.vliked` | Stores liked music & videos in separate Supabase `storm_liked_media` DB (`data/liked_media.db` fallback) |
| **`suser`** | `cogs/suser.py` | Enabled | `.suser` (`.finduser`, `.searchuser`) | Searches users by username, global display name, or nickname in one server ID, `this`, or `all` servers |
| **`example`** | `cogs/example.py` | Disabled | `.hello` | Minimal starter template showing how to build a custom cog (enable with `.cog enable example`) |

### How Cogs Run & How to Manage Them

1. **Automatic Startup**
   - When the bot receives commands or messages, `CogManager.bootstrap()` scans `cogs/`, skips any cog listed in `disabled_cogs` (in `config.txt`) or marked `"enabled": False` in `COG`, and calls each cog's `setup(registry)` (or loads its `COMMANDS` dict).
   - Loaded cog commands automatically register in `.help` and can hook into `on_message` and `on_message_delete`.
2. **Live Management in Discord Chat** (`.cog`, `.cogs`, `.plugin`, `.plugins`)
   ```text
   .cog list                 # Show all cogs and their status (LOADED / DISABLED / UNLOADED / ERROR)
   .cog info <name>          # View version, author, commands, aliases, hooks, and errors
   .cog load <name>          # Load an unloaded cog live
   .cog unload <name>        # Unload a cog and unregister its commands/hooks
   .cog reload <name|all>    # Hot-reload one or all cogs without restarting the bot
   .cog enable <name>        # Enable and persist in config.txt
   .cog disable <name>       # Disable and persist in config.txt
   .cog create <name>        # Scaffold a new cog in cogs/<name>.py and load it immediately
   ```
3. **Create Your Own Cog**
   Run `.cog create mycog`, or drop a file at `cogs/mycog.py`:
   ```python
   COG = {
       "name": "mycog",
       "version": "1.0.0",
       "author": "you",
       "description": "Custom cog",
       "enabled": True,
   }

   def handle_pingme(ctx):
       return [f"Hi {ctx.author_name}!"], "MYCOG", f"Hi **{ctx.author_name}**!"

   def setup(registry):
       registry.register_command("pingme", handle_pingme, desc="Say hi.", usage=".pingme")
   ```
   Then run `.cog reload all` (or `.cog load mycog`) in chat to activate it immediately.

---

## 📋 QUICK SETUP & DEPLOYMENT

### 1. Prerequisites
- **Python 3.10+**
- `ffmpeg` installed and added to your system PATH (required for audio conversion, video merging, and music streaming).
- Keep `yt-dlp` up to date (`pip install -U yt-dlp`) for reliable YouTube extraction.

### 2. Installation
Clone the repository from **rayzien**:
```bash
git clone https://github.com/rayzien/stormgod.git
cd stormgod
pip install -r requirements.txt
```

### 3. Configuration (`.env` & Optional Supabase)
Copy `.env.example` to `.env`:
```ini
PROJECT_NAME=STORM GOD

# Optional: keep your Discord token here, OR leave it blank and store it
# in Supabase table `storm_config` (key='token', category='auth').
DISCORD_TOKEN=

# Optional: Supabase database (all tables use the `storm_` prefix)
USE_SUPABASE=true
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_PUBLISHABLE_KEY=your_publishable_key
SUPABASE_SECRET_KEY=your_secret_or_service_role_key
```
To set up tables on a Supabase project without affecting any existing tables, run [supabase_schema.sql](supabase_schema.sql):
- **`storm_config`** — tokens, API keys, prefix, quality settings, and `disabled_cogs`
- **`storm_saved_messages`** — messages saved via `.save` / `.saved` (falls back to local SQLite if Supabase is disabled)
- **`storm_media_history`** — history of all downloaded music & videos (falls back to `data/media_history.db`)
- **`storm_liked_media`** — separate database for liked music & videos via `.like` / `.liked` (falls back to `data/liked_media.db`)
- **`storm_history`** — optional event history table

Row Level Security (RLS) is enabled on all `storm_*` tables with no anonymous read policies, so `storm_config` stays private to your server-side `SUPABASE_SECRET_KEY` / `service_role` key.

*(Config precedence: local `config.txt` overlaid by Supabase `storm_config` — which is authoritative when `RENDER=true` or `DOCKER=1` — with `.env` / env `DISCORD_TOKEN` fallback only if still unset. Never commit `.env` or share tokens. Self-botting is against Discord TOS.)*

### 4. Running the Engine
Start the backend and the Web UI simultaneously:
```bash
python main.py
```
Open your browser and navigate to `http://localhost:8085` to access the Project Storm God control panel.

### 5. One-Click Cloud Deployment (Render Docker)
Click the **Deploy to Render** button at the top of this README (or connect your fork in Render using the included [`render.yaml`](render.yaml) Blueprint and [`Dockerfile`](Dockerfile)):
- Uses **Docker** (`runtime: docker`, `USE_SUPABASE: "true"`) with automatic `/healthz` health checks and zero blocking prompts; set **only** your Supabase credentials (`SUPABASE_URL`, `SUPABASE_SECRET_KEY`) in Render Dashboard -> **Environment** (all tokens and settings remain inside Supabase `storm_config`, with optional `DASHBOARD_PASSWORD` to lock the UI and zero secrets committed to Git).
- Single-port cloud fallbacks built in: if WebSocket port `8086` is unavailable over HTTPS/cloud proxies, the Web UI automatically switches to **Server-Sent Events (`/api/events`)** and **HTTP state polling (`/api/state`)**, and boots safely even before a token or `config.txt` is created.

See [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md) for full details.

---

## 👨‍💻 CREDITS & AUTHOR

**PROJECT STORM GOD** was conceptualized, designed, and developed by **rayzien**.
- **GitHub**: [rayzien](https://github.com/rayzien)

If this project helped you, please consider giving it a star on GitHub! 

---

<div align="center">
<i>Built for efficiency. Designed by rayzien.</i>
</div>
