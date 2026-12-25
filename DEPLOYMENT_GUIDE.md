# PROJECT STORMGOD: Setup & Deployment Guide

Welcome to **Project Stormgod v4**! This guide covers running Stormgod locally or deploying it to the cloud on Render.com.

---

## ⚙️ CONFIG.TXT TEMPLATE (Local Use Only)

For local runs, `config.txt` in the root folder holds local settings (it is gitignored):

```ini
# --- PROJECT STORMGOD CONFIGURATION ---

# 1. Credentials
token=YOUR_DISCORD_USER_TOKEN
listener_id=self
prefix=.

# 2. Automation Settings
catch_enabled=true
target_channel=YOUR_DISCORD_CHANNEL_ID

# 3. Spammer / Trigger Settings (Optional)
spam_enabled=false
spam_channel_id=YOUR_SPAM_CHANNEL_ID
spam_delay=8.0

# 4. Alerts
notifications_enabled=true
```

> [!WARNING]
> **NEVER commit your Discord token or `.env` / `config.txt` to Git!**
> On Render.com, only set your Supabase credentials (`SUPABASE_URL`, `SUPABASE_SECRET_KEY`) in Render Dashboard → **Environment** (plus optional `DASHBOARD_PASSWORD`); Discord tokens (`token`, `token2`) and all settings stay stored inside your Supabase `storm_config` table.

---

## 💻 DEPLOYMENT METHOD 1: LOCAL MACHINE (Windows / macOS / Linux)

### Prerequisites
- **Python 3.11** or higher.
- **Git** and **FFmpeg** (optional, required for MP3/video muxing via `yt-dlp`).

### Instructions
1. **Clone your Fork**
   ```bash
   git clone https://github.com/YOUR_USERNAME/stormgod.git
   cd stormgod
   ```

2. **Install Dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Launch the Core Engine**
   ```bash
   python main.py
   ```

4. **Open the Dashboard**
   Open `http://localhost:8085` in your browser and configure your token under **Profiles**.

---

## ☁️ DEPLOYMENT METHOD 2: ONE-CLICK RENDER.COM (DOCKER)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/rayzien/STORMGOD)

Project Storm God ships with [`render.yaml`](render.yaml), [`Dockerfile`](Dockerfile), and [`.dockerignore`](.dockerignore) configured for **one-click Docker Blueprint deploys** on Render (`plan: free`):

### Built-In Cloud Features
- **Zero-Config Boot**: Boots cleanly even without `config.txt` or `.env` on disk, serving the Web UI immediately with `/healthz` (`GET` and `HEAD`) passing.
- **Supabase-Only Cloud Store**: `USE_SUPABASE=true` is enabled by default in `render.yaml`. Add only `SUPABASE_URL` and `SUPABASE_SECRET_KEY` (or `SUPABASE_SERVICE_ROLE_KEY`) in Render Environment after running [`supabase_schema.sql`](supabase_schema.sql) in your Supabase SQL Editor, and STORMGOD automatically loads your Discord `token`, `token2`, channels, AFK, custom phrases, and settings from `storm_config` (plus `storm_saved_messages`, `storm_media_history`, and `storm_liked_media`).
- **Dashboard Lock & Token Redaction**: When `RENDER=true`, API state/config endpoints never expose raw Discord tokens back to browsers. Set optional `DASHBOARD_PASSWORD` to require Basic/Bearer authentication on dashboard routes while keeping `/healthz` open for Render probes.
- **Single-Port Live Dashboard Fallback**: Render exposes a single `$PORT` over HTTPS (`10000` by default). The dashboard automatically uses **Server-Sent Events (`/api/events`)** and **`/api/state` polling** over that same HTTP/HTTPS port.

### Instructions
1. **Prepare Your Supabase Project (One Time)**:
   - Run [`supabase_schema.sql`](supabase_schema.sql) in Supabase SQL Editor (creates `storm_config` and companion `storm_*` tables with RLS enabled) and add your `token` row (or paste it later in Web UI -> **Profiles**).
2. **One-Click Blueprint Deploy**:
   - Click **Deploy to Render** above (or fork `rayzien/STORMGOD` and select **New + → Blueprint** on [Render.com](https://render.com)).
   - The Blueprint defaults to `plan: free` with `USE_SUPABASE=true` and zero blocking secret prompts — click **Deploy Blueprint**.
3. **Add Your Supabase Credentials in Render Environment**:
   - Open your Render service → **Environment** and add only your Supabase credentials: `SUPABASE_URL` and `SUPABASE_SECRET_KEY` (`SUPABASE_SERVICE_ROLE_KEY`). All Discord tokens and bot settings live inside your Supabase `storm_config` table.
   - Recommended for public Render URLs: also set `DASHBOARD_PASSWORD` in Render Dashboard → **Environment** to password-protect the dashboard.
4. **Wait for Docker Build & Live Status**:
   - Render builds the Docker container (`Dockerfile`), verifies `/healthz` (`GET`/`HEAD`), and exposes your HTTPS dashboard URL automatically.
