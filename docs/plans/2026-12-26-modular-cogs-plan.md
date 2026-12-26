# STORM GOD Modular Cogs & Settings Overhaul Implementation Plan

> Execute inline task-by-task with `godmode:test-first` (RED -> GREEN -> REFACTOR), `godmode:completion-gate`, and individual per-cog commits + GitHub releases (`c-*`).

**Goal:** Deliver Foundation (UI/UX Settings alignment + zero emojis + Settings Search + Per-Cog/Category Toggles + OSINT Category + Save/Track Profile Vault + Owner/Gateway Cog Hooks) followed sequentially by 12 modular cogs and updated `README.md`, cutting one GitHub release per cog.
**Design:** `docs/plans/2026-12-26-modular-cogs-design.md`
**Stack:** Python 3.13+, stdlib `http.server` / `sqlite3` / `ast` / `secrets`, `requests`, `Pillow`, vanilla HTML/CSS/JS, Playwright + pytest.

## Global Constraints
- Pure ASCII inside Discord replies (zero Unicode emojis anywhere in commands or UI).
- Preserve single `#home-suser-query` input in `pages/index.html`.
- No fake/mock data in production paths; real APIs, real SQLite, real Gateway events, real SSRF/owner checks.
- Tests verified after final edit of each task (`python -m pytest -v`) and UI audited in headless Chromium without console/page errors.

---

### Task 0: Foundation — UI Alignment, Zero Emojis, CogManager Hooks, Settings Search/Toggles, OSINT Category & Profile Vault
**Files:**
- Create: `cogs/_shared.py`
- Modify: `cog_manager.py:50-140,200-285,355-485`
- Modify: `commands/__init__.py:35-65,260-285`
- Modify: `main.py:525-585`
- Modify: `utility_controller.py:290-305`
- Modify: `web_server.py:1070-1100,1492-1609,1990-1996`
- Modify: `pages/settings.html` (fix `CFG_4` `.card`, remove `⚡`, add `#settings-search-input`, Modular Cogs Switchboard, Dedicated OSINT Category, Per-Cog Settings BELOW `CFG_1–CFG_3`)
- Modify: `pages/about.html`, `pages/history.html`, `pages/premium.html`, `common/menue.js`, `common/style.css` (strip remaining emojis; align cards)
- Modify: `pages/profiles.html`, `common/common.js` (Save/Track Profile buttons + Settings Search/Cog toggle/Per-Cog Settings JS + zero emojis)
- Test: `tests/test_modular_foundation.py`

**Interfaces:**
- Produces in `cogs/_shared.py`: `get_db()`, `safe_public_get(url, ...)`, `safe_public_head(url, ...)`, `confine_path(base_dir, user_path)`, `clamp_ascii(text, max_len)`
- Produces in `cog_manager.py`: `CogRegistry.register_command(..., owner_only=False, category=None)`, `CogManager.set_category_enabled(cat_cogs, enabled)`, `CommandEntry.owner_only`, `CommandEntry.category`
- Produces in `cogs/_shared.py`: `save_profile_record(profile)`, `list_saved_profiles()`, `set_track_profile(uid, track, snapshot=None)`, `record_profile_change(uid, field, old_val, new_val)`, `list_tracked_profiles()`
- Produces HTTP endpoints: `POST /api/cogs`, `GET /api/profiles/vault`, `POST /api/profiles/save`, `POST /api/profiles/track`
- Steps:
  1. Write failing tests in `tests/test_modular_foundation.py` (owner_only cog enforcement in public mode, `POST /api/cogs` enable/disable persistence & category toggle, `POST /api/profiles/save` + `/track` + SQLite persistence, SSRF rejection on `safe_public_get`, `#settings-search-input` / zero `#home-suser-query` regression / zero emojis in HTML/JS).
  2. Run pytest -> confirm RED.
  3. Implement `cogs/_shared.py`, `cog_manager.py`, `commands/__init__.py`, `main.py`, `utility_controller.py`, `web_server.py`, and UI HTML/CSS/JS updates cleanly.
  4. Run full `pytest -v` + headless Playwright screenshot inspection of Settings & Profiles -> confirm GREEN.
  5. Commit Foundation cleanly (`feat(foundation): cog owner gates, profile vault, stacked settings UI, zero emojis`).

---

### Task 1 (`c-text-tools`): Text & Formatting Cog
- **Create:** `cogs/c-text-tools.py`, `tests/test_cog_text_tools.py`
- **Commands:** `.ascii`, `.mock`, `.spoiler`, `.embed`
- **Settings keys:** `text_ascii_width`, `text_embed_accent`
- **Verify & Ship:** Test-first -> GREEN -> `pytest -v` -> commit -> tag `c-text-tools` -> `gh release create c-text-tools`

### Task 2 (`c-lookups`): Quick & Web Lookups Cog
- **Create:** `cogs/c-lookups.py`, `tests/test_cog_lookups.py`
- **Commands:** `.crypto`, `.stock`, `.weather`, `.define`, `.tz`, `.github`, `.reddit`, `.movie`, `.tv`, `.anime`, `.manga`
- **Live APIs:** CoinGecko, Yahoo Finance, Open-Meteo, DictionaryAPI, Python tz table+`zoneinfo`, GitHub API, Reddit RSS/JSON fallback, iTunes Movies, TVMaze, AniList+Kitsu
- **Settings keys:** `lookup_currency`, `lookup_temp_unit`, `lookup_default_tz`
- **Verify & Ship:** Offline unit tests + live public API check -> `pytest -v` -> commit -> tag `c-lookups` -> `gh release create c-lookups`

### Task 3 (`c-presence`): Custom Rich Presence Cog
- **Create:** `cogs/c-presence.py`, `tests/test_cog_presence.py`
- **Commands (`owner_only=True`):** `.rp`, `.playing`, `.streaming`, `.listening`, `.watching`
- **Settings keys:** `rp_default_type`, `rp_default_text`, `rp_stream_url`
- **Verify & Ship:** Test OP 3 Gateway payload dispatch (`activities` type 0/1/2/3, timestamps, buttons/url) -> `pytest -v` -> commit -> tag `c-presence` -> `gh release create c-presence`

### Task 4 (`c-profile-tools`): Avatar, Banner & Save/Track Profile Cog
- **Create:** `cogs/c-profile-tools.py`, `tests/test_cog_profile_tools.py`
- **Commands:** `.av`, `.banner`, `.srvicon`, `.saveprofile` (`owner_only`), `.trackprofile` (`owner_only`)
- **Hooks:** `on_user_update`, `on_guild_member_update`, `on_presence_update` logging changes for tracked profiles into `profile_changes`
- **Settings keys:** `profile_avatar_size`, `profile_auto_track`
- **Verify & Ship:** Test high-res Discord CDN URLs, `.saveprofile`, `.trackprofile`, and simulated `USER_UPDATE` change detection -> `pytest -v` -> commit -> tag `c-profile-tools` -> `gh release create c-profile-tools`

### Task 5 (`c-macros`): Auto-React & Text Macros Cog
- **Create:** `cogs/c-macros.py`, `tests/test_cog_macros.py`
- **Commands (`owner_only=True`):** `.autoreact`, `.macro`
- **Hooks:** `on_message` expanding short macros for self via `PATCH /messages/{id}` & reacting via Discord reactions endpoint when rules match
- **Settings keys:** `macros_json`, `autoreact_json`, `macros_auto_expand`
- **Verify & Ship:** Test-first -> `pytest -v` -> commit -> tag `c-macros` -> `gh release create c-macros`

### Task 6 (`c-chat-utils`): Chat, Translation, Transcription & Backup Cog
- **Create:** `cogs/c-chat-utils.py`, `tests/test_cog_chat_utils.py`
- **Commands:** `.firstmsg`, `.ghostping` (`on_message` + `on_message_delete`), `.typing` (`owner_only`), `.exportchat` (`owner_only`), `.translate` (`on_message` auto-translate per channel + manual), `.transcribe` (Whisper/HF STT API via `requests`), `.srvbackup` (`owner_only`), `.mutuals`
- **Settings keys:** `translate_target_lang`, `translate_auto_channels`, `stt_api_url`, `stt_api_key`, `typing_hide_all`
- **Verify & Ship:** Test export path confinement, ghostping capture, live MyMemory translate check -> `pytest -v` -> commit -> tag `c-chat-utils` -> `gh release create c-chat-utils`

### Task 7 (`c-recon`): Server & Channel Reconnaissance Cog
- **Create:** `cogs/c-recon.py`, `tests/test_cog_recon.py`
- **Commands:** `.perms`, `.hiddenchannels`, `.roles`, `.steal` (`owner_only`), `.srvbanner`, `.vctrack` (`on_voice_state_update`), `.botdetect`, `.webhookinfo`, `.inviteinfo`, `.acttrack` (`on_presence_update`)
- **Settings keys:** `recon_watch_vc_ids`, `recon_watch_act_ids`, `recon_alert_channel`
- **Verify & Ship:** Test bitfield permission math, hidden channel diffing, role sorting, bot/human stats, VC & activity event hooks -> `pytest -v` -> commit -> tag `c-recon` -> `gh release create c-recon`

### Task 8 (`c-productivity`): Personal Productivity & Dev Tools Cog
- **Create:** `cogs/c-productivity.py`, `tests/test_cog_productivity.py`
- **Commands:** `.calc`, `.jsonfmt`, `.regex`; (`owner_only=True`): `.run`, `.passgen`, `.todo`, `.habit`, `.pomo`, `.clip`, `.sysstats`, `.speedtest`, `.upload`, `.note`
- **Settings keys:** `prod_pomo_minutes`, `prod_notes_channel`, `prod_allow_code_run`
- **Verify & Ship:** Test AST calc blocking `__import__`, isolated `python -I` timeout, SQLite todos/habits/notes CRUD, `.upload` path-traversal rejection -> `pytest -v` -> commit -> tag `c-productivity` -> `gh release create c-productivity`

### Task 9 (`c-osint-discord`): OSINT Discord Footprint & Metadata Cog
- **Create:** `cogs/c-osint-discord.py`, `tests/test_cog_osint_discord.py`
- **Commands:** `.snowflake`, `.userhist` (`on_user_update`/`on_guild_member_update`), `.heatmap`, `.badges`, `.inviteresolve`
- **Settings keys:** `osint_track_history`
- **Verify & Ship:** Test real Discord epoch snowflake math, `public_flags` bitmask decoding, heatmap ASCII histogram + timezone offset inference -> `pytest -v` -> commit -> tag `c-osint-discord` -> `gh release create c-osint-discord`

### Task 10 (`c-osint-network`): OSINT Domain, IP & Network Intelligence Cog
- **Create:** `cogs/c-osint-network.py`, `tests/test_cog_osint_network.py`
- **Commands:** `.dns`, `.whois` (`.iplookup`/`.domain`), `.crt`, `.headers`, `.asn`, `.redirect`
- **Live APIs:** Cloudflare DoH, RDAP, `ipwho.is`, CertSpotter + `crt.sh`, SSRF-safe HTTP header/tech & hop tracer
- **Settings keys:** `osint_http_timeout`
- **Verify & Ship:** SSRF loopback/RFC6598 rejection tests + live `example.org` DoH/RDAP/CertSpotter verification -> `pytest -v` -> commit -> tag `c-osint-network` -> `gh release create c-osint-network`

### Task 11 (`c-osint-identity`): OSINT Cross-Platform Identity Search Cog
- **Create:** `cogs/c-osint-identity.py`, `tests/test_cog_osint_identity.py`
- **Commands:** `.usercheck`, `.ghcommits`, `.gravatar`, `.steam`
- **Live APIs:** Direct platform status probes (GitHub, PyPI, GitLab, HuggingFace, Reddit), GitHub `/users/{u}/events/public`, Gravatar MD5/SHA256, SteamID64/SteamID3 converter + Steam Community XML
- **Verify & Ship:** SteamID math + Gravatar hash + live public profile probes -> `pytest -v` -> commit -> tag `c-osint-identity` -> `gh release create c-osint-identity`

### Task 12 (`c-osint-media`): OSINT Media, Files & Web Archives + Docs Finalization
- **Create:** `cogs/c-osint-media.py`, `tests/test_cog_osint_media.py`
- **Commands:** `.exif`, `.revimg`, `.wayback`, `.gistsearch`
- **Docs:** Update `README.md` with full cog table, Settings UI search/toggles/OSINT docs, Save/Track Profile docs, and per-cog release notes; run final Playwright desktop+mobile audit and `pro` review before final tag/push!
- **Verify & Ship:** Real Pillow EXIF extraction test + Wayback/Gist live verification -> `pytest -v` -> commit `c-osint-media` + `README.md` -> tag `c-osint-media` -> `gh release create c-osint-media` (plus push `main`).
