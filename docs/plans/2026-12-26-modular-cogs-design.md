# STORM GOD Modular Cogs, OSINT, Profiles Vault & Settings Overhaul Design

Date: 2026-12-26. Status: Approved modular architecture (`"yes modular"`, real live data, zero emojis, stacked Settings UI).

## Intent
Extend STORM GOD cleanly with 12 plug-and-play modular cogs under `cogs/`, Save & Track Profile controls in User Finder and Profiles, a searchable & neatly aligned Settings UI (with zero emojis and per-category / per-cog enable toggles plus a dedicated OSINT Category placed below `CFG_1–CFG_3`), updated `README.md`, and an individual GitHub release (`c-*`) per cog.

## Goals & Anti-Goals
- **Real execution everywhere:** No simulated or fake placeholder answers. Every command calls live Discord REST/Gateway endpoints, live public JSON/RDAP/DoH/CT APIs, real SQLite persistence, or real local OS/network operations.
- **No UI/UX mismatch:** Keep `CFG_1–CFG_3` as the clean 3-column `.cards` header grid in `pages/settings.html`. Fix `CFG_4` (switch from mismatched `.glass-card` to `.card` with uppercase heading) and place `CFG_4`, Modular Cogs Toggles, Per-Cog Settings, and the OSINT Category cleanly BELOW in balanced multi-card sections.
- **Zero emojis:** Replace all Unicode pictographs (`⚡`, `🧩`, `🎵`, `🎬`, `💾`, `🔎`, `🖥️`, `👥`, `♥`, `★`) in HTML, JS, Python, and Discord replies with pure-ASCII labels or subtle monochrome geometric theme symbols (`◈`, `◎`, `⬡`, `✕` only where theme chrome uses them; pure ASCII inside Discord command outputs).
- **Single search box on Home:** `pages/index.html` retains strictly `#home-suser-query`. The Settings search bar (`#settings-search-input`) lives exclusively inside `pages/settings.html`.

## Architecture & Key Decisions (Agent's Calls Marked)
1. **Shared Cog Utilities (`cogs/_shared.py`):** Leading underscore keeps `CogManager.discover()` from loading helpers as a cog. Provides SSRF-safe public HTTP GET/HEAD helpers (reusing `awake_engine.is_safe_public_url` + redirect hop safety), shared SQLite initialization (`data/storm_modules.db`) with `RLock` and WAL mode, and pure-ASCII formatting helpers.
2. **Owner-Only Gating for Cogs (`cog_manager.py` & `commands/__init__.py`):**
   - `CommandEntry` adds `owner_only: bool = False` and `category: str = ""`.
   - `commands/__init__.py` enforces `entry.owner_only` via `is_owner_authorized(...)` BEFORE running any cog command in `PUBLIC` mode.
3. **Gateway Event Forwarding (`main.py` & `utility_controller.py`):**
   - Forward `PRESENCE_UPDATE`, `VOICE_STATE_UPDATE`, `GUILD_MEMBER_UPDATE`, and `USER_UPDATE` into `get_cog_manager().emit_hook(...)` so real-time trackers (`c-profile-tools`, `c-recon`, `c-osint-discord`) record actual Discord events without polling loops.
4. **Save Profile & Track Profile (`data/storm_modules.db` + `web_server.py` + UI + `c-profile-tools`):**
   - Tables `saved_profiles` (`user_id` PK, `username`, `global_name`, `avatar_url`, `banner_url`, `bio`, `mutual_guilds_json`, `note`, `saved_at`) and `tracked_profiles` (`user_id` PK, `label`, `last_username`, `last_global_name`, `last_avatar`, `last_status`, `last_activity`, `enabled`, `updated_at`) plus `profile_changes` (`id` AI, `user_id`, `field`, `old_val`, `new_val`, `detected_at`).
   - Optional Supabase mirror for `storm_saved_profiles` / config when configured cleanly without breaking offline SQLite.
   - Endpoints: `GET /api/profiles/vault`, `POST /api/profiles/save`, `POST /api/profiles/track`.
   - UI buttons rendered in User Finder full profile cards (`common/common.js`), Search result rows, and managed in `pages/profiles.html`.
5. **Settings UI & `/api/cogs` Control:**
   - Add `POST /api/cogs` (`enable`, `disable`, `reload`, `enable_category`, `disable_category`) backed by `CogManager` + `disabled_cogs`.
   - `pages/settings.html` places **Settings Search Bar (`#settings-search-input`)** at top of sections below `CFG_1–CFG_3`, followed by cleanly aligned `.cards` sections:
     - `SECTION A: ALWAYS-AWAKE & DAEMON` (`CFG_4` cleanly styled as `.card`)
     - `SECTION B: MODULAR COG SWITCHBOARD` (Category enable/disable toggles + individual enable/disable switch beside every cog across Core, Text/Utility, Recon, Productivity)
     - `SECTION C: OSINT INTELLIGENCE CATEGORY` (`CFG_OSINT`: category master switch + individual switches beside `c-osint-discord`, `c-osint-network`, `c-osint-identity`, `c-osint-media` + OSINT timeout/tracking settings)
     - `SECTION D: PER-COG SETTINGS & PRESETS` (separate inputs for Text Tools, Lookups, Rich Presence, Profile Grabber, Macros & Auto-React, Chat Utilities & STT/Translate, Recon, Productivity Tools).
6. **12 Modular Cogs (`cogs/c-*.py`):**
   - `c-text-tools` (`.ascii`, `.mock`, `.spoiler`, `.embed`)
   - `c-lookups` (`.crypto`, `.stock`, `.weather`, `.define`, `.tz`, `.github`, `.reddit`, `.movie`, `.tv`, `.anime`, `.manga`)
   - `c-presence` (`.rp`, `.playing`, `.streaming`, `.listening`, `.watching`)
   - `c-profile-tools` (`.av`, `.banner`, `.srvicon`, `.saveprofile`, `.trackprofile`)
   - `c-macros` (`.autoreact`, `.macro`)
   - `c-chat-utils` (`.firstmsg`, `.ghostping`, `.typing`, `.exportchat`, `.translate`, `.transcribe`, `.srvbackup`, `.mutuals`)
   - `c-recon` (`.perms`, `.hiddenchannels`, `.roles`, `.steal`, `.srvbanner`, `.vctrack`, `.botdetect`, `.webhookinfo`, `.inviteinfo`, `.acttrack`)
   - `c-productivity` (`.calc`, `.run`, `.jsonfmt`, `.regex`, `.passgen`, `.todo`, `.habit`, `.pomo`, `.clip`, `.sysstats`, `.speedtest`, `.upload`, `.note`)
   - `c-osint-discord` (`.snowflake`, `.userhist`, `.heatmap`, `.badges`, `.inviteresolve`)
   - `c-osint-network` (`.dns`, `.whois`, `.crt`, `.headers`, `.asn`, `.redirect`, `.iplookup`, `.domain`)
   - `c-osint-identity` (`.usercheck`, `.ghcommits`, `.gravatar`, `.steam`)
   - `c-osint-media` (`.exif`, `.revimg`, `.wayback`, `.gistsearch`)
7. **Security Invariants (Agent's Call):**
   - `.run`, `.clip`, `.sysstats`, `.speedtest`, `.upload`, `.todo`, `.habit`, `.note`, `.pomo`, `.passgen`, `.rp`/presence, `.autoreact`/`.macro`, `.steal`, `.exportchat`, `.typing`, `.srvbackup`, `.saveprofile`, `.trackprofile` marked `owner_only=True`.
   - `.upload` strictly confined via `os.path.realpath` inside `STORMGOD/uploads/` or `STORMGOD/downloads/`.
   - `.exportchat` and `.srvbackup` strictly confined inside `STORMGOD/exports/`.
   - `.run` uses `python -I` (isolated mode) or `node` with scrubbed environment, cwd inside `exports/`, 5-second hard timeout, truncated stdout/stderr, owner-only.
   - `.calc` uses safe AST arithmetic evaluator (no `eval`/`exec`, bounded exponentiation).
   - `.headers`, `.redirect`, `.exif`, `.extract` URLs validated with `is_safe_public_url()` and `allow_redirects=False` per hop.
   - `.gistsearch` searches only public GitHub code/gists (no leak/combo dumps).
   - Timezone conversion uses Python `zoneinfo` + built-in IANA/abbreviation table so `.tz` works without `tzdata` on Windows.
   - `.sysstats` uses pure stdlib ctypes/Win32 & `/proc` with optional `psutil` fallback so Render/Docker runs with zero extra packages.

## Acceptance Criteria
1. `pages/index.html` retains exactly ONE search input (`#home-suser-query`).
2. `pages/settings.html` shows `CFG_1–CFG_3` cleanly, `CFG_4` matches `.card` styling cleanly below, Search Bar (`#settings-search-input`) live-filters Settings cards/rows, every category & cog has a working Enable/Disable toggle persisting to `disabled_cogs` via `POST /api/cogs`, OSINT has its own dedicated category card, and zero emojis remain across UI/commands.
3. Save Profile & Track Profile buttons appear in User Finder results/profiles & `pages/profiles.html`, persist in `data/storm_modules.db`, and Gateway `USER_UPDATE`/`GUILD_MEMBER_UPDATE`/`PRESENCE_UPDATE` hooks record real changes into `profile_changes`.
4. All 12 modular cogs load cleanly via `CogManager`, pass `pytest` unit + real-API/SQLite/Playwright verification tests, `README.md` documents every cog & command accurately, and each cog (`c-*`) receives its own commit, git tag, and GitHub release.
