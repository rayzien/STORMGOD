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
> On Render.com, configure secrets via Render Dashboard → **Environment** (`DISCORD_TOKEN`, `DASHBOARD_PASSWORD`, etc.) or paste tokens in the Web UI **Profiles** tab.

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
- **Env Var Credentials & Dashboard Lock**: Pass `DISCORD_TOKEN` (and optional `DISCORD_TOKEN2`) in Render Environment without committing tokens into Git. Set `DASHBOARD_PASSWORD` to require Basic/Bearer authentication on the dashboard and APIs while keeping `/healthz` open for Render probes.
- **Token Redaction on Render**: When `RENDER=true`, API state/config endpoints never return raw Discord tokens back to the browser.
- **Single-Port Live Dashboard Fallback**: Render exposes a single `$PORT` over HTTPS (`10000` by default). The dashboard automatically uses **Server-Sent Events (`/api/events`)** and **`/api/state` polling** over that same HTTP/HTTPS port.
- **Persistence Fallback**: Set `USE_SUPABASE=true` + `SUPABASE_URL` + `SUPABASE_SECRET_KEY` for persistent cloud config/saved messages/media DBs, or run ephemeral local storage automatically when Supabase is disabled.

### Instructions
1. **One-Click Blueprint Deploy**:
   - Click **Deploy to Render** above (or fork `rayzien/STORMGOD` and select **New + → Blueprint** on [Render.com](https://render.com)).
   - The Blueprint defaults to `plan: free` with zero blocking secret prompts — click **Deploy Blueprint** and it builds immediately.
2. **Add Optional Environment Variables (Anytime)**:
   - Open the Web UI **Profiles** tab once deployed to paste your Discord token, **or** set `DISCORD_TOKEN` (and optional `DISCORD_TOKEN2`) in Render Dashboard → **Environment**.
   - Recommended for public Render URLs: set `DASHBOARD_PASSWORD` in Render Dashboard → **Environment** to password-protect the dashboard.
   - Optionally set `USE_SUPABASE=true`, `SUPABASE_URL`, and `SUPABASE_SECRET_KEY` in Render Dashboard → **Environment**.
3. **Wait for Docker Build & Live Status**:
   - Render builds the Docker container (`Dockerfile`), verifies `/healthz` (`GET`/`HEAD`), and exposes your HTTPS dashboard URL automatically.
