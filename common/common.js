/**
 * PROJECT STORMGOD v4.0.0
 * Developed by rayzien
 * 3-Color Pokémon Theme Common Shared Engine
 */

window.PROJECT_INFO = {
    name: "PROJECT STORMGOD",
    version: "v4.0.0",
    developer: "rayzien"
};

let socket = null;
let localConfig = {};
let notificationsEnabled = false;
let structuredCatches = [];
let _lastRenderedProfilesKey = '';

// Dynamic Audio Synthesizer Hook
const AudioContext = window.AudioContext || window.webkitAudioContext;
let audioCtx = null;

function playSound(type) {
    try {
        if (!audioCtx) {
            audioCtx = new AudioContext();
        }
        if (audioCtx.state === 'suspended') {
            audioCtx.resume();
        }
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        const now = audioCtx.currentTime;

        if (type === 'click') {
            osc.type = 'sine';
            osc.frequency.setValueAtTime(800, now);
            osc.frequency.exponentialRampToValueAtTime(150, now + 0.1);
            gain.gain.setValueAtTime(0.08, now);
            gain.gain.linearRampToValueAtTime(0.001, now + 0.1);
            osc.start(now);
            osc.stop(now + 0.1);
        } else if (type === 'toggle-on') {
            osc.type = 'triangle';
            osc.frequency.setValueAtTime(300, now);
            osc.frequency.exponentialRampToValueAtTime(600, now + 0.15);
            gain.gain.setValueAtTime(0.06, now);
            gain.gain.linearRampToValueAtTime(0.001, now + 0.15);
            osc.start(now);
            osc.stop(now + 0.15);
        } else if (type === 'toggle-off') {
            osc.type = 'triangle';
            osc.frequency.setValueAtTime(500, now);
            osc.frequency.exponentialRampToValueAtTime(250, now + 0.15);
            gain.gain.setValueAtTime(0.06, now);
            gain.gain.linearRampToValueAtTime(0.001, now + 0.15);
            osc.start(now);
            osc.stop(now + 0.15);
        } else if (type === 'success') {
            osc.type = 'sine';
            osc.frequency.setValueAtTime(523.25, now);
            osc.frequency.setValueAtTime(659.25, now + 0.08);
            osc.frequency.setValueAtTime(783.99, now + 0.16);
            osc.frequency.setValueAtTime(1046.50, now + 0.24);
            gain.gain.setValueAtTime(0.12, now);
            gain.gain.linearRampToValueAtTime(0.001, now + 0.5);
            osc.start(now);
            osc.stop(now + 0.5);
        } else if (type === 'fail') {
            osc.type = 'sawtooth';
            osc.frequency.setValueAtTime(220, now);
            osc.frequency.exponentialRampToValueAtTime(110, now + 0.3);
            gain.gain.setValueAtTime(0.03, now);
            gain.gain.linearRampToValueAtTime(0.001, now + 0.3);
            osc.start(now);
            osc.stop(now + 0.3);
        } else if (type === 'toast') {
            osc.type = 'sine';
            osc.frequency.setValueAtTime(440, now);
            osc.frequency.exponentialRampToValueAtTime(880, now + 0.2);
            gain.gain.setValueAtTime(0.06, now);
            gain.gain.linearRampToValueAtTime(0.001, now + 0.2);
            osc.start(now);
            osc.stop(now + 0.2);
        }
    } catch (e) {
        console.error("Audio synthesis error:", e);
    }
}

/* ─── NEW UI NOTIFICATION TOAST ─── */
function showToast(title, body) {
    playSound('toast');
    const ntTitle = document.getElementById('nt-title');
    const ntBody = document.getElementById('nt-body');
    const t = document.getElementById('notif-toast');
    
    if (ntTitle) ntTitle.textContent = title;
    if (ntBody) ntBody.textContent = body;
    if (t) {
        t.classList.add('show');
        setTimeout(() => t.classList.remove('show'), 4500);
    }
}

function closeToast() { 
    const t = document.getElementById('notif-toast');
    if (t) t.classList.remove('show');
}

let _sseSource = null;
let _sseRetryTimer = null;
let _pollTimer = null;
let _pollActive = false;
let _pollInFlight = false;
let _lastPolledConfigJson = null;
let _liveToastShown = false;
let _wsReconnectFailures = 0;
let _wsRetryTimer = null;

function fetchWithTimeout(url, options = {}, timeoutMs = 10000) {
    const opts = Object.assign({}, options || {});
    if (typeof AbortController === 'undefined' || !timeoutMs || timeoutMs <= 0) {
        return fetch(url, opts);
    }
    const ctrl = new AbortController();
    const extSignal = opts.signal;
    let onExtAbort = null;
    if (extSignal) {
        if (extSignal.aborted) {
            ctrl.abort();
        } else if (typeof extSignal.addEventListener === 'function') {
            onExtAbort = () => {
                try { ctrl.abort(); } catch (_) {}
            };
            extSignal.addEventListener('abort', onExtAbort, { once: true });
        }
    }
    opts.signal = ctrl.signal;
    const timer = setTimeout(() => {
        try { ctrl.abort(); } catch (_) {}
    }, timeoutMs);
    return fetch(url, opts).finally(() => {
        clearTimeout(timer);
        if (extSignal && onExtAbort && typeof extSignal.removeEventListener === 'function') {
            extSignal.removeEventListener('abort', onExtAbort);
        }
    });
}

function _setNetStatus(active, label = 'System Active') {
    const badge = document.getElementById('net-badge');
    const badgetxt = document.getElementById('badge-txt');
    if (badge && badgetxt) {
        badge.className = active ? 'status-badge connected' : 'status-badge';
        badgetxt.textContent = label;
    }
}

let _latestAccountsState = { connected: 0, configured: 0, accounts: [] };
let _selectedNavSlot = parseInt((typeof localStorage !== 'undefined' && localStorage.getItem('sg_active_nav_slot')) || '1', 10) || 1;
const _navProfileInFlight = {};
const _navProfileFailTs = {};

function _readNavProfileCache() {
    try {
        const raw = sessionStorage.getItem('sg_nav_profiles_v1');
        if (!raw) return {};
        const parsed = JSON.parse(raw);
        return (parsed && typeof parsed === 'object') ? parsed : {};
    } catch (_) {
        return {};
    }
}

function _writeNavProfileCache(key, data) {
    try {
        const cache = _readNavProfileCache();
        cache[key] = { ts: Date.now(), data };
        sessionStorage.setItem('sg_nav_profiles_v1', JSON.stringify(cache));
    } catch (_) {}
}

function _collectConfiguredAccountSlots() {
    const slotsMap = {};
    const cfg = (typeof localConfig === 'object' && localConfig) ? localConfig : {};
    const rawKeys = Object.keys(cfg).filter(k => k.startsWith('token') && !k.startsWith('token_status') && !k.endsWith('_configured'));
    const cfgFlagKeys = Object.keys(cfg).filter(k => k.startsWith('token') && k.endsWith('_configured') && cfg[k]).map(k => k.slice(0, -'_configured'.length));
    const keys = [...new Set([...rawKeys, ...cfgFlagKeys])].sort((a, b) => {
        if (a === 'token') return -1;
        if (b === 'token') return 1;
        return a.localeCompare(b, undefined, { numeric: true });
    });
    for (const k of keys) {
        const tok = normalizeTokenInput(cfg[k] || '');
        const isConfiguredFlag = Boolean(cfg[`${k}_configured`]);
        if ((!tok || tok === 'YOUR_TOKEN_HERE') && !isConfiguredFlag) continue;
        const suffix = k.slice('token'.length);
        const sKey = 'token_status' + suffix;
        const slotNum = suffix === '' ? 1 : (parseInt(suffix, 10) || (Object.keys(slotsMap).length + 1));
        slotsMap[slotNum] = {
            slot: slotNum,
            token: tok === 'YOUR_TOKEN_HERE' ? '' : tok,
            configured: Boolean((tok && tok !== 'YOUR_TOKEN_HERE') || isConfiguredFlag),
            enabled: String(cfg[sKey] || 'enabled').trim().toLowerCase() === 'enabled',
        };
    }
    const gwList = Array.isArray(_latestAccountsState.accounts) ? _latestAccountsState.accounts : [];
    for (const acc of gwList) {
        const slotNum = Number(acc.slot || 1);
        if (!slotsMap[slotNum]) {
            slotsMap[slotNum] = { slot: slotNum, token: '', configured: true, enabled: true, gw: acc };
        } else {
            slotsMap[slotNum].gw = acc;
        }
    }
    return Object.values(slotsMap).sort((a, b) => a.slot - b.slot);
}

function closeNavAccountMenu() {
    const dd = document.getElementById('nav-account-dropdown');
    const btn = document.getElementById('nav-account-btn');
    if (dd) dd.style.display = 'none';
    if (btn) btn.setAttribute('aria-expanded', 'false');
}

function toggleNavAccountMenu(ev) {
    if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
    const dd = document.getElementById('nav-account-dropdown');
    const btn = document.getElementById('nav-account-btn');
    if (!dd) return;
    const willOpen = dd.style.display === 'none' || !dd.style.display;
    dd.style.display = willOpen ? 'block' : 'none';
    if (btn) btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    if (willOpen) refreshNavAccountWidget();
}

function selectNavAccount(slotNum) {
    _selectedNavSlot = Number(slotNum) || 1;
    try { localStorage.setItem('sg_active_nav_slot', String(_selectedNavSlot)); } catch (_) {}
    refreshNavAccountWidget();
    closeNavAccountMenu();
    const acc = _collectConfiguredAccountSlots().find(a => a.slot === _selectedNavSlot);
    const label = (acc && acc.gw && acc.gw.username) ? acc.gw.username : `Account ${slotNum}`;
    showToast('ACCOUNT', `Active view: ${label}`);
}

function refreshNavAccountWidget() {
    const pfpEl = document.getElementById('nav-account-pfp');
    const dotEl = document.getElementById('nav-account-dot');
    const badgeEl = document.getElementById('nav-multi-badge');
    const btnEl = document.getElementById('nav-account-btn');
    const listEl = document.getElementById('nav-account-list');
    const hdrEl = document.getElementById('nav-acc-header-title');
    if (!pfpEl) return;

    const slots = _collectConfiguredAccountSlots();
    const cache = _readNavProfileCache();
    const now = Date.now();

    const rows = slots.map(s => {
        const snap = (typeof _profileSnapshotBySlot === 'object' && _profileSnapshotBySlot[s.slot]) || null;
        const tokKey = s.token ? s.token.slice(0, 14) : `slot_${s.slot}`;
        const cachedEntry = cache[tokKey];
        const cachedData = (cachedEntry && (now - cachedEntry.ts) < 180000) ? cachedEntry.data : null;
        const prof = snap || cachedData;

        if (!s.gw && !prof && (s.token || s.configured) && !_navProfileInFlight[tokKey] && (!(_navProfileFailTs[tokKey]) || (now - _navProfileFailTs[tokKey]) > 60000)) {
            _navProfileInFlight[tokKey] = true;
            const meUrl = (s.token ? `/api/discord/me?token=${encodeURIComponent(s.token)}` : `/api/discord/me?slot=${encodeURIComponent(s.slot)}`) + '&cache_only=1';
            fetchWithTimeout(meUrl, {}, 8000)
                .then(r => r.ok ? r.json() : null)
                .then(d => {
                    if (d && d.id) {
                        _writeNavProfileCache(tokKey, d);
                    } else if (d && !d.pending) {
                        _navProfileFailTs[tokKey] = Date.now();
                    }
                })
                .catch(() => { _navProfileFailTs[tokKey] = Date.now(); })
                .finally(() => {
                    delete _navProfileInFlight[tokKey];
                    refreshNavAccountWidget();
                });
        }

        const uid = (s.gw && s.gw.id) || (prof && prof.id) || '';
        const avFromProf = prof && (prof.avatar_url || (prof.avatar ? `https://cdn.discordapp.com/avatars/${prof.id}/${prof.avatar}.${String(prof.avatar).startsWith('a_') ? 'gif' : 'png'}?size=64` : ''));
        const avatar = _safeHttpsUrl((s.gw && s.gw.avatar_url) || avFromProf) || (uid ? getDefaultDiscordAvatar(uid) : '/assets/app_icon.png');
        const displayName = (prof && (prof.global_name || prof.username)) || (s.gw && s.gw.username) || `Account ${s.slot}`;
        const handle = (prof && prof.username) ? `@${prof.username}` : ((s.gw && s.gw.id) ? `ID: ${s.gw.id}` : (s.enabled ? 'Token configured' : 'Paused / Hold'));
        const online = Boolean(s.gw);
        const failedAuth = Boolean(!s.gw && _navProfileFailTs[tokKey]);
        return {
            slot: s.slot,
            avatar,
            displayName,
            handle,
            enabled: s.enabled,
            online,
            failedAuth,
        };
    });

    if (!rows.length) {
        pfpEl.src = '/assets/app_icon.png';
        if (dotEl) {
            dotEl.style.background = 'var(--c1)';
            dotEl.style.boxShadow = '0 0 8px var(--c1)';
        }
        if (badgeEl) badgeEl.style.display = 'none';
        if (btnEl) btnEl.title = 'No Discord Account Connected — Click for options';
        if (hdrEl) hdrEl.textContent = 'ACCOUNTS (0)';
        if (listEl) {
            listEl.innerHTML = `<div style="padding:14px; font-size:12px; color:rgba(255,255,255,0.65); line-height:1.45;">No active Discord account connected yet. Open <a href="/pages/profiles.html" style="color:var(--c2); text-decoration:underline;">Profiles</a> to add your user token.</div>`;
        }
        return;
    }

    let active = rows.find(r => r.slot === _selectedNavSlot) || rows.find(r => r.online) || rows[0];
    _selectedNavSlot = active.slot;

    pfpEl.src = active.avatar;
    const activeColor = active.online ? '#00e676' : (active.failedAuth ? '#ff3333' : 'var(--c2)');
    if (dotEl) {
        dotEl.style.background = activeColor;
        dotEl.style.boxShadow = `0 0 8px ${activeColor}`;
        dotEl.title = active.online ? 'Connected' : (active.failedAuth ? 'Invalid/Expired Token' : 'Configured');
    }
    if (btnEl) btnEl.title = `${active.displayName} (${active.handle})${rows.length > 1 ? ` — ${rows.length} accounts` : ''}`;

    if (badgeEl) {
        if (rows.length > 1) {
            badgeEl.textContent = `${rows.length} ▾`;
            badgeEl.style.display = 'inline-flex';
        } else {
            badgeEl.style.display = 'none';
        }
    }
    if (hdrEl) hdrEl.textContent = rows.length > 1 ? `ACCOUNTS (${rows.length}) — SWITCH` : 'ACTIVE ACCOUNT';

    if (listEl) {
        listEl.innerHTML = rows.map(r => {
            const isSel = r.slot === active.slot;
            const stCol = r.online ? '#00e676' : (r.failedAuth ? '#ff3333' : 'var(--c2)');
            const stLbl = r.online ? 'ONLINE' : (r.failedAuth ? 'INVALID' : (r.enabled ? 'WAIT' : 'HOLD'));
            return `
                <button type="button" class="nav-acc-item ${isSel ? 'active' : ''}" role="menuitem" onclick="selectNavAccount(${r.slot})">
                    <div style="position:relative; flex-shrink:0;">
                        <img src="${_escapeHtml(r.avatar)}" alt="${_escapeHtml(r.displayName)}" style="width:32px; height:32px; border-radius:50%; object-fit:cover; border:1.5px solid ${stCol}; background:#111; display:block;" onerror="this.onerror=null;this.src='/assets/app_icon.png';">
                        <span style="position:absolute; bottom:0; right:0; width:8px; height:8px; border-radius:50%; background:${stCol}; border:1.5px solid #050505;"></span>
                    </div>
                    <div style="min-width:0; flex:1;">
                        <div style="font-size:12px; font-weight:700; color:#fff; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${_escapeHtml(r.displayName)}</div>
                        <div style="font-size:10px; color:var(--c2); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${_escapeHtml(r.handle)}</div>
                    </div>
                    <div style="display:flex; flex-direction:column; align-items:flex-end; gap:2px; flex-shrink:0;">
                        <span style="font-size:9px; font-weight:700; letter-spacing:0.08em; color:${stCol};">${stLbl}</span>
                        ${isSel ? '<span style="font-size:8px; color:rgba(255,255,255,0.65); letter-spacing:0.08em;">ACTIVE</span>' : `<span style="font-size:8px; color:rgba(255,255,255,0.35);">#${r.slot}</span>`}
                    </div>
                </button>`;
        }).join('');
    }
}

document.addEventListener('click', (e) => {
    const wrap = document.getElementById('nav-account-wrap');
    if (wrap && !wrap.contains(e.target)) {
        closeNavAccountMenu();
    }
});

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        closeNavAccountMenu();
    }
});

function _handleLiveFrame(frame) {
    if (!frame || typeof frame !== 'object') return;
    const msg = frame;
    if (frame.type === 'config') {
        localConfig = frame.data;
        renderConfigToInputs();
        refreshNavAccountWidget();
        if (document.getElementById('profiles-container')) {
            renderDynamicProfiles();
        }
    } else if (frame.type === 'log') {
        appendSystemLog(frame.data);
    } else if (frame.type === 'logs' && Array.isArray(frame.data)) {
        frame.data.forEach(item => appendSystemLog(item));
    } else if (msg.type === 'structured_logs') {
        structuredCatches = msg.data || [];
        try {
            localStorage.setItem('structuredCatches', JSON.stringify(structuredCatches));
        } catch (_) {}
        if (document.getElementById('catchesGallery')) {
            renderCatchesGallery();
        }
        updateAcquisitionsMetrics();
    } else if (msg.type === 'history_cleared') {
        structuredCatches = [];
        try {
            localStorage.setItem('structuredCatches', JSON.stringify(structuredCatches));
        } catch (_) {}
        if (document.getElementById('catchesGallery')) {
            renderCatchesGallery();
        }
        updateAcquisitionsMetrics();
        showToast('History Cleared', 'The catch history database has been wiped.');
    } else if (msg.type === 'structured_log') {
        handleNewCaptureLog(frame.data);
    } else if (frame.type === 'engine_state') {
        handleEngineState(frame.data, frame.image_url);
    } else if (frame.type === 'balance_update') {
        const pEl = document.getElementById('metric-credits') || document.getElementById('metric-pokecoins');
        if (pEl) {
            pEl.textContent = parseInt(frame.data || 0).toLocaleString();
        }
    } else if (frame.type === 'accounts_status') {
        updateConnectedAccountsUI(frame.data);
    } else if (frame.type === 'media_stats') {
        updateMediaStatsUI(frame.data);
    } else if (frame.type === 'cmd_activity') {
        updateCmdActivityUI(frame.data);
    } else if (frame.type === 'sent_replies') {
        updateSentRepliesUI(frame.data);
    } else if (frame.type === 'activity') {
        updateActivityFeedUI(frame.data);
    } else if (frame.type === 'awake_status') {
        updateAwakeUI(frame.data);
    }
}

function _stopPollingFallback() {
    _pollActive = false;
    if (_pollTimer) {
        clearTimeout(_pollTimer);
        clearInterval(_pollTimer);
        _pollTimer = null;
    }
}

function _startPollingFallback() {
    if (_pollActive) return;
    _pollActive = true;
    const pollOnce = async () => {
        if (!_pollActive) return;
        if (_pollInFlight) {
            _pollTimer = setTimeout(pollOnce, 3500);
            return;
        }
        _pollInFlight = true;
        try {
            const res = await fetchWithTimeout('/api/state', { cache: 'no-store' }, 8000);
            if (res.ok) {
                const snap = await res.json();
                _setNetStatus(true, 'System Active');
                if (snap.config) {
                    const cfgJson = JSON.stringify(snap.config);
                    if (cfgJson !== _lastPolledConfigJson) {
                        _lastPolledConfigJson = cfgJson;
                        _handleLiveFrame({ type: 'config', data: snap.config });
                    }
                }
                if (snap.accounts) _handleLiveFrame({ type: 'accounts_status', data: snap.accounts });
                if (snap.media) _handleLiveFrame({ type: 'media_stats', data: snap.media });
                if (snap.cmd_activity) _handleLiveFrame({ type: 'cmd_activity', data: snap.cmd_activity });
                if (snap.sent_replies) _handleLiveFrame({ type: 'sent_replies', data: snap.sent_replies });
                if (snap.activity) _handleLiveFrame({ type: 'activity', data: snap.activity });
                if (snap.awake) _handleLiveFrame({ type: 'awake_status', data: snap.awake });
            }
        } catch (_) {
            _setNetStatus(false, 'Reconnecting...');
        } finally {
            _pollInFlight = false;
            if (_pollActive) {
                _pollTimer = setTimeout(pollOnce, 3500);
            }
        }
    };
    pollOnce();
}

function _connectSSEFallback() {
    if (typeof EventSource === 'undefined') {
        _startPollingFallback();
        return;
    }
    if (_sseRetryTimer) {
        clearTimeout(_sseRetryTimer);
        _sseRetryTimer = null;
    }
    if (_sseSource) {
        try { _sseSource.close(); } catch (_) {}
        _sseSource = null;
    }
    const es = new EventSource('/api/events');
    _sseSource = es;

    es.onopen = () => {
        if (_sseRetryTimer) {
            clearTimeout(_sseRetryTimer);
            _sseRetryTimer = null;
        }
        _stopPollingFallback();
        _setNetStatus(true, 'System Active');
        if (!_liveToastShown) {
            _liveToastShown = true;
            showToast('SYSTEM', 'Live Stream Connected');
        }
    };

    es.onmessage = (event) => {
        try {
            const frame = JSON.parse(event.data);
            _handleLiveFrame(frame);
        } catch (_) {}
    };

    es.onerror = () => {
        try { es.close(); } catch (_) {}
        if (_sseSource !== es) return;
        _sseSource = null;
        _startPollingFallback();
        if (_sseRetryTimer) clearTimeout(_sseRetryTimer);
        _sseRetryTimer = setTimeout(() => {
            _sseRetryTimer = null;
            if (!_sseSource && (!socket || socket.readyState !== WebSocket.OPEN)) {
                _connectSSEFallback();
            }
        }, 6000);
    };
}

async function connectWebSocket() {
    const isHttps = window.location.protocol === 'https:';
    const isLocalHost = ['localhost', '127.0.0.1', ''].includes(window.location.hostname);
    if (isHttps || !isLocalHost) {
        _connectSSEFallback();
        return;
    }

    let wsPort = 0;
    try {
        const res = await fetchWithTimeout('/api/state', { cache: 'no-store' }, 8000);
        if (res.ok) {
            const snap = await res.json();
            wsPort = Number(snap.ws_port || 0);
            if (snap.config) {
                _lastPolledConfigJson = JSON.stringify(snap.config);
                _handleLiveFrame({ type: 'config', data: snap.config });
            }
            if (snap.accounts) _handleLiveFrame({ type: 'accounts_status', data: snap.accounts });
            if (snap.media) _handleLiveFrame({ type: 'media_stats', data: snap.media });
            if (snap.cmd_activity) _handleLiveFrame({ type: 'cmd_activity', data: snap.cmd_activity });
            if (snap.sent_replies) _handleLiveFrame({ type: 'sent_replies', data: snap.sent_replies });
            if (snap.activity) _handleLiveFrame({ type: 'activity', data: snap.activity });
            if (snap.awake) _handleLiveFrame({ type: 'awake_status', data: snap.awake });
        }
    } catch (_) {
        _connectSSEFallback();
        return;
    }

    if (!wsPort || wsPort <= 0) {
        _connectSSEFallback();
        return;
    }

    if (_wsRetryTimer) {
        clearTimeout(_wsRetryTimer);
        _wsRetryTimer = null;
    }
    let opened = false;
    let fellBack = false;
    const triggerFallback = () => {
        if (fellBack) return;
        fellBack = true;
        _connectSSEFallback();
    };
    try {
        socket = new WebSocket('ws://' + window.location.hostname + ':' + wsPort);
    } catch (_) {
        triggerFallback();
        return;
    }

    socket.onopen = () => {
        opened = true;
        _wsReconnectFailures = 0;
        if (_wsRetryTimer) {
            clearTimeout(_wsRetryTimer);
            _wsRetryTimer = null;
        }
        if (_sseSource) {
            try { _sseSource.close(); } catch (_) {}
            _sseSource = null;
        }
        _stopPollingFallback();
        _setNetStatus(true, 'System Active');
        if (!_liveToastShown) {
            _liveToastShown = true;
            showToast('SYSTEM', 'WebSocket Connected');
        }
    };

    socket.onclose = () => {
        if (!opened) {
            triggerFallback();
            return;
        }
        _wsReconnectFailures += 1;
        _setNetStatus(false, 'System Offline');
        if (_wsRetryTimer) clearTimeout(_wsRetryTimer);
        const expDelay = Math.min(30000, 3000 * Math.pow(2, Math.min(4, _wsReconnectFailures - 1)));
        const jittered = Math.round(expDelay * (0.8 + Math.random() * 0.4));
        _wsRetryTimer = setTimeout(() => {
            _wsRetryTimer = null;
            connectWebSocket();
        }, jittered);
    };

    socket.onerror = () => {
        if (!opened) {
            try { socket.close(); } catch (_) {}
            triggerFallback();
        }
    };

    socket.onmessage = (event) => {
        try {
            const frame = JSON.parse(event.data);
            _handleLiveFrame(frame);
        } catch (_) {}
    };
}

let cmdActivityState = { status: 'IDLE', current: '', author: '', time: '', history: [] };
let asciiTick = 0;

function _escapeHtml(str) {
    return String(str || '').replace(/[&<>"']/g, ch => (
        { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
    ));
}

function _safeHttpsUrl(url) {
    if (typeof url !== 'string') return '';
    const trimmed = url.trim();
    if (!/^https:\/\//i.test(trimmed)) return '';
    if (/[\s"'()<>\\`]/.test(trimmed)) return '';
    return trimmed;
}

function _safeHexColor(hex) {
    if (typeof hex !== 'string') return '';
    const trimmed = hex.trim();
    return /^#[0-9a-fA-F]{3,8}$/.test(trimmed) ? trimmed : '';
}

function updateCmdActivityUI(data) {
    if (!data) return;
    cmdActivityState = data;
    const stateEl = document.getElementById('ascii-state');
    const detailsEl = document.getElementById('flow-details');
    const listEl = document.getElementById('cmd-recent-list');
    const st = String(data.status || 'IDLE').toUpperCase();

    if (stateEl) {
        stateEl.textContent = st === 'PROCESSING' ? 'EXEC' : st;
        stateEl.style.color = st === 'PROCESSING'
            ? 'var(--c2)'
            : st === 'ERROR'
                ? 'var(--c1)'
                : st === 'DONE'
                    ? '#fff'
                    : 'var(--c2)';
    }

    if (detailsEl) {
        const cur = data.current || '';
        const auth = data.author ? ` (${data.author})` : '';
        if (st === 'PROCESSING' && cur) {
            detailsEl.innerHTML = `&gt; running: ${_escapeHtml(cur)}${_escapeHtml(auth)}<span id="ascii-cursor">_</span>`;
        } else if (cur) {
            const tag = st === 'ERROR' ? 'failed' : 'last';
            detailsEl.innerHTML = `&gt; ${tag}: ${_escapeHtml(cur)}${_escapeHtml(auth)}<span id="ascii-cursor">_</span>`;
        } else {
            detailsEl.innerHTML = `&gt; awaiting commands...<span id="ascii-cursor">_</span>`;
        }
    }

    if (listEl) {
        const hist = Array.isArray(data.history) ? data.history : [];
        if (!hist.length) {
            listEl.innerHTML = '<div>-- no commands executed yet --</div>';
        } else {
            listEl.innerHTML = hist.slice(0, 4).map(item => {
                const ist = String(item.status || 'DONE').toUpperCase();
                const tag = ist === 'PROCESSING' ? '[..]' : ist === 'ERROR' ? '[!!]' : '[OK]';
                const color = ist === 'PROCESSING' ? 'var(--c2)' : ist === 'ERROR' ? 'var(--c1)' : '#fff';
                const t = item.time ? `${_escapeHtml(item.time)} ` : '';
                const au = item.author ? ` · ${_escapeHtml(item.author)}` : '';
                return `<div style="white-space:nowrap; overflow:hidden; text-overflow:ellipsis;"><span style="color:${color}; font-weight:700;">${tag}</span> ${t}<span style="color:#fff;">${_escapeHtml(item.cmd)}</span>${au}</div>`;
            }).join('');
        }
    }
}

function tickAsciiLoader() {
    const spinEl = document.getElementById('ascii-spinner');
    const barEl = document.getElementById('ascii-bar');
    const cursorEl = document.getElementById('ascii-cursor');
    if (!spinEl || !barEl) return;

    const frames = ['|', '/', '-', '\\'];
    const st = String(cmdActivityState.status || 'IDLE').toUpperCase();
    asciiTick = (asciiTick + 1) % 10000;

    if (st === 'PROCESSING') {
        spinEl.textContent = `[${frames[asciiTick % frames.length]}]`;
        spinEl.style.color = 'var(--c2)';
        const pos = asciiTick % 10;
        let bar = '';
        for (let i = 0; i < 10; i++) {
            bar += (i === pos || i === (pos + 9) % 10) ? '#' : '=';
        }
        barEl.textContent = `[${bar}]`;
        barEl.style.color = 'var(--c1)';
    } else if (st === 'ERROR') {
        spinEl.textContent = '[!]';
        spinEl.style.color = 'var(--c1)';
        barEl.textContent = '[xxxx------]';
        barEl.style.color = 'var(--c1)';
    } else if (st === 'DONE') {
        spinEl.textContent = '[*]';
        spinEl.style.color = '#fff';
        barEl.textContent = '[##########]';
        barEl.style.color = 'var(--c2)';
    } else {
        spinEl.textContent = `[${frames[Math.floor(asciiTick / 2) % frames.length]}]`;
        spinEl.style.color = 'var(--c1)';
        const width = 10;
        const cycle = (width - 1) * 2;
        const idx = asciiTick % cycle;
        const pos = idx < width ? idx : cycle - idx;
        let bar = '';
        for (let i = 0; i < width; i++) {
            bar += i === pos ? '>' : '-';
        }
        barEl.textContent = `[${bar}]`;
        barEl.style.color = 'var(--c2)';
    }

    if (cursorEl) {
        cursorEl.style.opacity = (Math.floor(asciiTick / 3) % 2 === 0) ? '1' : '0';
    }
}

setInterval(tickAsciiLoader, 120);

function updateMediaStatsUI(stats) {
    if (!stats) return;
    const mEl = document.getElementById('metric-media-music');
    const vEl = document.getElementById('metric-media-video');
    const tEl = document.getElementById('metric-media-total');
    const fEl = document.getElementById('metric-media-failed');
    const sText = document.getElementById('media-status-text');
    const sDot = document.getElementById('media-status-dot');
    const sBadge = document.getElementById('media-status-badge');
    const lastEl = document.getElementById('media-last-title');

    if (mEl) mEl.textContent = Number(stats.music || 0);
    if (vEl) vEl.textContent = Number(stats.video || 0);
    if (tEl) tEl.textContent = Number(stats.total || 0);
    if (fEl) fEl.textContent = Number(stats.failed || 0);

    const status = String(stats.status || 'IDLE').toUpperCase();
    const active = Number(stats.active || 0);
    if (sText) {
        sText.textContent = active > 0 ? `DOWNLOADING (${active})` : status;
    }
    if (sDot && sBadge) {
        if (active > 0 || status === 'DOWNLOADING') {
            sDot.style.background = 'var(--c2)';
            sBadge.style.borderColor = 'var(--c2)';
            sBadge.style.color = 'var(--c2)';
        } else if (status === 'ERROR') {
            sDot.style.background = 'var(--c1)';
            sBadge.style.borderColor = 'var(--c1)';
            sBadge.style.color = 'var(--c1)';
        } else {
            sDot.style.background = '#00e676';
            sBadge.style.borderColor = 'rgba(255,255,255,0.22)';
            sBadge.style.color = '#fff';
        }
    }
    if (lastEl) {
        if (stats.last_title) {
            lastEl.textContent = active > 0
                ? `Downloading: ${stats.last_title}`
                : `Last: ${stats.last_title}`;
        } else {
            lastEl.textContent = 'Status: Ready for .mdl / .vdl / .extract';
        }
    }
}

function updateConnectedAccountsUI(status) {
    if (status && typeof status === 'object') {
        _latestAccountsState = status;
        refreshNavAccountWidget();
        if (Number(status.connected || 0) > 0 && !_homeGuildsLoaded && document.getElementById('home-suser-scope-mode')) {
            loadHomeSearchGuilds(false, true);
        }
    }
    const countEl = document.getElementById('accounts-connected-count');
    const dotEl = document.getElementById('accounts-connected-dot');
    const badgeEl = document.getElementById('accounts-connected-badge');
    if (!countEl || !status) return;

    const connected = Number(status.connected || 0);
    const configured = Number(status.configured || 0);
    countEl.textContent = `${connected} / ${configured}`;

    if (dotEl && badgeEl) {
        if (connected > 0) {
            dotEl.style.background = '#00e676';
            badgeEl.style.borderColor = 'rgba(255,255,255,0.35)';
            badgeEl.style.color = '#fff';
        } else if (configured > 0) {
            dotEl.style.background = 'var(--c2)';
            badgeEl.style.borderColor = 'var(--c2)';
            badgeEl.style.color = 'var(--c2)';
        } else {
            dotEl.style.background = 'rgba(255,255,255,0.35)';
            badgeEl.style.borderColor = 'rgba(255,255,255,0.16)';
            badgeEl.style.color = 'rgba(255,255,255,0.6)';
        }
    }

    const list = Array.isArray(status.accounts) ? status.accounts : [];
    const stackEl = document.getElementById('accounts-avatar-stack');
    if (stackEl) {
        stackEl.innerHTML = list.slice(0, 6).map((a, i) => {
            const url = a.avatar_url || 'https://cdn.discordapp.com/embed/avatars/0.png';
            const ml = i === 0 ? '0' : '-8px';
            return `<img src="${_escapeHtml(url)}" alt="${_escapeHtml(a.username || 'Account')}" title="${_escapeHtml(a.username || a.id || 'Account')}" style="width:20px; height:20px; border-radius:50%; object-fit:cover; border:2px solid #00e676; margin-left:${ml}; background:#000;" onerror="this.src='https://cdn.discordapp.com/embed/avatars/0.png'">`;
        }).join('');
    }
    if (badgeEl) {
        badgeEl.title = list.length
            ? `Connected: ${list.map(a => a.username || a.id || 'Account').join(', ')}`
            : `${connected} connected of ${configured} configured`;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    fetch('/api/accounts')
        .then(r => r.ok ? r.json() : null)
        .then(data => { if (data) updateConnectedAccountsUI(data); })
        .catch(() => {});
    fetch('/api/media')
        .then(r => r.ok ? r.json() : null)
        .then(data => { if (data) updateMediaStatsUI(data); })
        .catch(() => {});
    fetch('/api/commands')
        .then(r => r.ok ? r.json() : null)
        .then(data => { if (data) updateCmdActivityUI(data); })
        .catch(() => {});
    fetch('/api/replies')
        .then(r => r.ok ? r.json() : null)
        .then(d => { if (d && Array.isArray(d.items)) updateSentRepliesUI(d.items); })
        .catch(() => {});
    fetch('/api/activity')
        .then(r => r.ok ? r.json() : null)
        .then(d => { if (d && Array.isArray(d.items)) updateActivityFeedUI(d.items); })
        .catch(() => {});
    fetch('/api/awake')
        .then(r => r.ok ? r.json() : null)
        .then(d => { if (d) updateAwakeUI(d); })
        .catch(() => {});
    loadCogsSummary();
    loadAfkPanel();
    if (document.getElementById('settings-cogs-grid') || document.getElementById('settings-osint-card')) {
        loadSettingsCogs();
    }
    if (document.getElementById('profiles-vault-container') || document.getElementById('home-suser-section')) {
        loadProfileVault();
    }
});

function updateSentRepliesUI(items) {
    const listEl = document.getElementById('home-sent-replies-list');
    const cntEl = document.getElementById('home-replies-count');
    const rows = Array.isArray(items) ? items : [];
    if (cntEl) cntEl.textContent = `${rows.length} SENT`;
    if (!listEl) return;
    if (!rows.length) {
        listEl.innerHTML = '<div style="color:rgba(255,255,255,0.42); font-family:\'Space Grotesk\',sans-serif; font-size:12px; padding:12px 4px;">No AFK or Trigger replies sent yet. Enable AFK or add a phrase above.</div>';
        return;
    }
    listEl.innerHTML = rows.slice(0, 25).map(it => {
        const isAfk = String(it.kind || 'AFK').toUpperCase() === 'AFK';
        const tagCol = isAfk ? 'var(--c1)' : 'var(--c2)';
        const scope = it.trigger ? ` · ${_escapeHtml(it.trigger)}` : (it.guild_id ? ' · server' : ' · DM');
        const promptLine = it.prompt_snippet ? `<div style="color:rgba(255,255,255,0.52); font-size:11px; margin-top:3px;">In: &ldquo;${_escapeHtml(it.prompt_snippet)}&rdquo;</div>` : '';
        return `
            <div class="sg-feed-row" style="border-left-color:${tagCol};">
                <div style="display:flex; justify-content:space-between; gap:8px; align-items:center; flex-wrap:wrap;">
                    <span><strong style="color:${tagCol};">[${_escapeHtml(it.kind || 'REPLY')}]</strong> &rarr; <strong>@${_escapeHtml(it.author_name || 'User')}</strong><span style="color:rgba(255,255,255,0.5); font-size:11px;">${scope}</span></span>
                    <span style="color:rgba(255,255,255,0.42); font-size:10px; font-family:monospace;">${_escapeHtml(it.time || '')}</span>
                </div>
                ${promptLine}
                <div style="color:#fff; margin-top:3px;">Sent: ${_escapeHtml(it.reply_text || '')}</div>
            </div>`;
    }).join('');
}

async function clearHomeSentReplies() {
    try {
        await fetch('/api/replies/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        updateSentRepliesUI([]);
        showToast('CLEARED', 'Sent replies log cleared.');
    } catch (_) {}
}

let _lastAwakeState = null;

function updateAwakeUI(data) {
    if (!data) return;
    _lastAwakeState = data;
    const enabled = Boolean(data.enabled);
    const sw = document.getElementById('homeAwakeSwitch');
    if (sw) sw.className = 'toggle-switch' + (enabled ? ' active' : '');
    const sSw = document.getElementById('settingsAwakeSwitch');
    if (sSw) sSw.className = 'toggle-switch' + (enabled ? ' active' : '');
    const sleepSw = document.getElementById('settingsAwakeSleepSwitch');
    if (sleepSw) sleepSw.className = 'toggle-switch' + (data.prevent_sleep ? ' active' : '');

    const badge = document.getElementById('home-awake-badge');
    if (badge) {
        badge.textContent = enabled
            ? `AWAKE: ACTIVE (${Number(data.interval_sec || 480)}S)`
            : 'AWAKE: PAUSED';
        badge.style.color = enabled ? '#00e676' : 'var(--c1)';
    }

    const pingStat = data.last_ping_ok === true
        ? `OK ${data.last_ping_status || 200} (${Number(data.last_ping_latency_ms || 0)}ms)`
        : (data.last_ping_error ? `ERR` : 'idle');
    const targetTxt = data.resolved_target_url || '(awaiting public host)';
    const meta = document.getElementById('home-awake-meta');
    if (meta) {
        meta.textContent = `Target: ${targetTxt} | Pings: ${Number(data.ping_count || 0)} (${pingStat}) | Watchdog: ${Number(data.gateway_checks || 0)}/${Number(data.gateway_restarts || 0)}`;
    }

    const urlIn = document.getElementById('awake_keep_alive_url');
    if (urlIn && document.activeElement !== urlIn) {
        urlIn.value = data.keep_alive_url || '';
    }
    const intIn = document.getElementById('awake_interval_sec');
    if (intIn && document.activeElement !== intIn) {
        intIn.value = Number(data.interval_sec || 480);
    }
    const tel = document.getElementById('settings-awake-telemetry');
    if (tel) {
        const dbStat = data.last_db_ok === true ? `OK @ ${data.last_db_ping_at || '-'}` : (data.last_db_error || 'idle');
        tel.innerHTML =
            `Resolved Target: <strong>${_escapeHtml(targetTxt)}</strong><br>` +
            `HTTP Pings: <strong>${Number(data.ping_count || 0)}</strong> (Fails: ${Number(data.ping_fail_count || 0)}) &middot; Last: ${_escapeHtml(pingStat)} ${data.last_ping_at ? '@ ' + _escapeHtml(data.last_ping_at) : ''}<br>` +
            `Gateway Watchdog: <strong>${Number(data.gateway_checks || 0)}</strong> checks / <strong>${Number(data.gateway_restarts || 0)}</strong> restarts &middot; Supabase: ${_escapeHtml(dbStat)}`;
    }
}

async function toggleHomeAwake() {
    const next = !(_lastAwakeState ? _lastAwakeState.enabled : true);
    try {
        const r = await fetch('/api/awake', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ awake_enabled: next }),
        });
        const d = await r.json();
        if (!r.ok) {
            showToast('AWAKE ERROR', d.error || 'Failed to update Always-Awake.');
            return;
        }
        if (d.awake) {
            updateAwakeUI(d.awake);
            showToast('AWAKE SYSTEM', next ? 'Always-Awake enabled.' : 'Always-Awake paused.');
        }
    } catch (e) {
        showToast('AWAKE ERROR', String(e));
    }
}

async function toggleSettingsAwake() {
    await toggleHomeAwake();
}

async function toggleSettingsAwakeSleep() {
    const next = !(_lastAwakeState && _lastAwakeState.prevent_sleep);
    try {
        const r = await fetch('/api/awake', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ awake_prevent_sleep: next }),
        });
        const d = await r.json();
        if (!r.ok) {
            showToast('OS SLEEP ERROR', d.error || 'Failed to update sleep lock.');
            return;
        }
        if (d.awake) {
            updateAwakeUI(d.awake);
            showToast('OS SLEEP LOCK', next ? 'Local OS sleep lock enabled.' : 'Local OS sleep lock disabled.');
        }
    } catch (e) {
        showToast('OS SLEEP ERROR', String(e));
    }
}

async function saveSettingsAwake() {
    const urlIn = document.getElementById('awake_keep_alive_url');
    const intIn = document.getElementById('awake_interval_sec');
    const payload = {
        keep_alive_url: urlIn ? urlIn.value.trim() : '',
        awake_interval_sec: intIn ? Number(intIn.value || 480) : 480,
    };
    try {
        const r = await fetch('/api/awake', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const d = await r.json();
        if (!r.ok) {
            showToast('INVALID URL', d.error || 'Failed to save Awake config.');
            return;
        }
        if (d.awake) updateAwakeUI(d.awake);
        showToast('AWAKE SAVED', 'Always-Awake settings persisted.');
    } catch (e) {
        showToast('ERROR', String(e));
    }
}

async function pingAwakeNow(actionName = 'ping') {
    try {
        const r = await fetch('/api/awake', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: actionName }),
        });
        const d = await r.json();
        if (!r.ok) {
            showToast('PING ERROR', d.error || `HTTP ${r.status}`);
            return;
        }
        if (d.awake) updateAwakeUI(d.awake);
        const p = d.ping || {};
        showToast('AWAKE PING', p.ok ? `HTTP ${p.status_code} (${p.latency_ms}ms)` : (p.error || d.error || 'No public URL configured yet'));
    } catch (e) {
        showToast('PING ERROR', String(e));
    }
}

function updateActivityFeedUI(items) {
    const listEl = document.getElementById('home-live-history-list');
    const cntEl = document.getElementById('home-activity-count');
    const rows = Array.isArray(items) ? items : [];
    if (cntEl) cntEl.textContent = `${rows.length} EVENTS`;
    if (!listEl) return;
    if (!rows.length) {
        listEl.innerHTML = '<div style="color:rgba(255,255,255,0.42); font-family:\'Space Grotesk\',sans-serif; font-size:12px; padding:12px 4px;">Waiting for engine activity (commands, saves, downloads, VC)...</div>';
        return;
    }
    listEl.innerHTML = rows.slice(0, 30).map(it => {
        const kind = String(it.kind || 'SYS').toUpperCase();
        const st = String(it.status || 'INFO').toUpperCase();
        const bdr = st === 'ERROR' ? 'var(--c1)' : (kind === 'AFK' || kind === 'TRIGGER' || kind === 'VC' ? 'var(--c2)' : 'rgba(255,255,255,0.35)');
        const detail = it.detail ? `<div style="color:rgba(255,255,255,0.52); font-size:11px; margin-top:2px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${_escapeHtml(it.detail)}</div>` : '';
        return `
            <div class="sg-feed-row" style="border-left-color:${bdr};">
                <div style="display:flex; justify-content:space-between; gap:8px; align-items:center;">
                    <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;"><strong style="color:${bdr};">[${_escapeHtml(kind)}]</strong> <span style="color:#fff;">${_escapeHtml(it.summary || '')}</span></span>
                    <span style="color:rgba(255,255,255,0.42); font-size:10px; font-family:monospace; flex-shrink:0;">${_escapeHtml(it.time || '')}</span>
                </div>
                ${detail}
            </div>`;
    }).join('');
}

let homeAfkState = { afk_enabled: false, afk_msg: '', custom_phrases: [], backend: 'local' };

async function loadCogsSummary() {
    const totalEl = document.getElementById('metric-cogs-total');
    if (!totalEl) return;
    try {
        const r = await fetch('/api/cogs');
        if (!r.ok) return;
        const d = await r.json();
        totalEl.textContent = Number(d.total || 0);
        const lEl = document.getElementById('metric-cogs-loaded');
        const oEl = document.getElementById('metric-cogs-off');
        const listEl = document.getElementById('cogs-pill-list');
        if (lEl) lEl.textContent = Number(d.loaded || 0);
        if (oEl) oEl.textContent = Number((d.disabled || 0) + (d.unloaded || 0) + (d.error || 0));
        if (listEl && Array.isArray(d.cogs)) {
            listEl.innerHTML = d.cogs.map(c => {
                const ok = c.status === 'LOADED';
                const col = ok ? '#fff' : (c.status === 'ERROR' ? 'var(--c1)' : 'rgba(255,255,255,0.4)');
                const bdr = ok ? 'var(--c2)' : (c.status === 'ERROR' ? 'var(--c1)' : 'rgba(255,255,255,0.14)');
                return `<span class="sg-tag" style="border-color:${bdr}; color:${col};">${_escapeHtml(c.name)}</span>`;
            }).join('');
        }
    } catch (_) {}
}

async function loadAfkPanel() {
    if (!document.getElementById('afk-hero-box')) return;
    try {
        const r = await fetch('/api/afk');
        if (!r.ok) return;
        homeAfkState = await r.json();
        renderAfkPanel();
    } catch (_) {}
}

function renderAfkPanel() {
    const sw = document.getElementById('homeAfkSwitch');
    const msgInput = document.getElementById('homeAfkMsg');
    const badge = document.getElementById('afk-sync-badge');
    const listEl = document.getElementById('custom-phrases-list');
    if (sw) sw.className = 'toggle-switch' + (homeAfkState.afk_enabled ? ' active' : '');
    if (msgInput && document.activeElement !== msgInput) msgInput.value = homeAfkState.afk_msg || '';
    if (badge) {
        const isSb = homeAfkState.backend === 'supabase';
        badge.textContent = `SYNCED: ${isSb ? 'SUPABASE (storm_config)' : 'LOCAL'}`;
        badge.style.color = isSb ? 'var(--c2)' : 'rgba(255,255,255,0.5)';
    }
    if (listEl) {
        const items = Array.isArray(homeAfkState.custom_phrases) ? homeAfkState.custom_phrases : [];
        if (!items.length) {
            listEl.innerHTML = '<div style="color:rgba(255,255,255,0.35); font-size:11px; letter-spacing:0.06em; text-transform:uppercase;">No custom phrases yet</div>';
        } else {
            listEl.innerHTML = items.map((it, idx) => `
                <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; padding:5px 8px; background:rgba(255,255,255,0.03); border-left:2px solid var(--c1);">
                    <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;"><strong style="color:var(--c2);">${_escapeHtml(it.phrase)}</strong> → ${_escapeHtml(it.reply)}</span>
                    <button type="button" onclick="deleteCustomPhrase(${idx})" style="background:none; border:none; color:var(--c1); cursor:pointer; font-size:12px;">✕</button>
                </div>`).join('');
        }
    }
}

async function _persistAfkState(patch) {
    Object.assign(homeAfkState, patch);
    renderAfkPanel();
    try {
        const r = await fetch('/api/afk', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(patch),
        });
        if (r.ok) {
            const d = await r.json();
            homeAfkState.backend = d.backend || homeAfkState.backend;
            renderAfkPanel();
            showToast('SAVED', `Synced to ${homeAfkState.backend === 'supabase' ? 'Supabase' : 'local config'}.`);
        }
    } catch (e) {
        showToast('ERROR', `Failed to save AFK settings: ${e}`);
    }
}

function toggleHomeAFK() {
    _persistAfkState({ afk_enabled: !homeAfkState.afk_enabled });
}

function saveHomeAfkMsg() {
    const val = (document.getElementById('homeAfkMsg')?.value || '').trim();
    _persistAfkState({ afk_msg: val });
}

function addCustomPhrase() {
    const tEl = document.getElementById('phraseTriggerInput');
    const rEl = document.getElementById('phraseReplyInput');
    const phrase = (tEl?.value || '').trim();
    const reply = (rEl?.value || '').trim();
    if (!phrase || !reply) {
        showToast('ERROR', 'Enter both a trigger phrase and reply.');
        return;
    }
    const next = [...(homeAfkState.custom_phrases || []), { phrase, reply }];
    if (tEl) tEl.value = '';
    if (rEl) rEl.value = '';
    _persistAfkState({ custom_phrases: next });
}

function deleteCustomPhrase(idx) {
    const next = (homeAfkState.custom_phrases || []).filter((_, i) => i !== idx);
    _persistAfkState({ custom_phrases: next });
}

/* ══ HOME USER SEARCH GUI (.suser) ══ */
let _homeSuserTimer = null;
let _homeSuserDebounce = null;
let _homeSuserPoll = null;
let _homeSuserAbort = null;
let _homeGuildsLoaded = false;
let _homeGuildsInFlight = false;
const _userProfileReqSeq = {};
const _userProfileAbort = {};
const _profileFetchAbort = {};
let _userProfilesBatchAbort = null;
const _serversLoadInFlight = {};
const _channelsLoadInFlight = {};

function copyTextValue(val, btn) {
    const text = String(val || '');
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).catch(() => {});
    }
    if (btn) {
        const orig = btn.textContent;
        btn.textContent = 'COPIED';
        setTimeout(() => { btn.textContent = orig; }, 1200);
    }
    showToast('COPIED', text);
}

async function loadHomeSearchGuilds(forceRefresh = false, cacheOnly = false) {
    const selectEl = document.getElementById('home-suser-scope-mode');
    const countEl = document.getElementById('home-suser-server-count');
    if (!selectEl) return;
    if (_homeGuildsLoaded && !forceRefresh) return;
    if (_homeGuildsInFlight) return;
    _homeGuildsInFlight = true;

    const prevVal = selectEl.value || 'all';
    if (countEl) countEl.textContent = cacheOnly ? 'GATEWAY SYNC...' : 'SYNCING SERVERS...';
    try {
        const params = [];
        if (forceRefresh) params.push('refresh=1');
        if (cacheOnly && !forceRefresh) params.push('cache_only=1');
        const url = '/api/discord/guilds' + (params.length ? `?${params.join('&')}` : '');
        const r = await fetchWithTimeout(url, {}, 10000);
        if (!r.ok) {
            if (countEl) countEl.textContent = 'ALL SERVERS & DMs';
            return;
        }
        const guilds = await r.json();
        if (!Array.isArray(guilds)) {
            if (countEl) countEl.textContent = (guilds && guilds.safe_mode) ? 'SAFE MODE (WAIT READY)' : 'ALL SERVERS & DMs';
            return;
        }
        if (guilds.length > 0) _homeGuildsLoaded = true;
        const sorted = [...guilds].sort((a, b) => String(a.name || '').localeCompare(String(b.name || '')));
        let optionsHtml = `<option value="all" style="background:#000;">All Servers &amp; Contacts (${sorted.length})</option>`;
        for (const g of sorted) {
            if (!g || !g.id) continue;
            const gid = _escapeHtml(String(g.id));
            const gname = _escapeHtml(String(g.name || g.id));
            optionsHtml += `<option value="${gid}" style="background:#000;">Server: ${gname}</option>`;
        }
        optionsHtml += `<option value="server" style="background:#000;">Specific Server ID...</option>`;
        selectEl.innerHTML = optionsHtml;
        if ([...selectEl.options].some(o => o.value === prevVal)) {
            selectEl.value = prevVal;
        }
        if (countEl) countEl.textContent = `${sorted.length} SERVER(S) + DMs`;
    } catch (_) {
        if (countEl) countEl.textContent = 'ALL SERVERS & DMs';
    } finally {
        _homeGuildsInFlight = false;
    }
}

function handleHomeSuserScopeChange() {
    const mode = document.getElementById('home-suser-scope-mode')?.value || 'all';
    const sid = document.getElementById('home-suser-server-id');
    if (sid) sid.style.display = mode === 'server' ? 'block' : 'none';
    const q = (document.getElementById('home-suser-query')?.value || '').trim();
    if (q) runHomeUserSearch(true);
}

function clearHomeUserSearch() {
    const qInput = document.getElementById('home-suser-query');
    const clearBtn = document.getElementById('home-suser-clear-btn');
    const statusEl = document.getElementById('home-suser-status');
    const resultsEl = document.getElementById('home-suser-results');
    const profileEl = document.getElementById('home-suser-full-profile');
    if (_homeSuserDebounce) {
        clearTimeout(_homeSuserDebounce);
        _homeSuserDebounce = null;
    }
    if (_homeSuserPoll) {
        clearTimeout(_homeSuserPoll);
        _homeSuserPoll = null;
    }
    if (_homeSuserAbort) {
        _homeSuserAbort.abort();
        _homeSuserAbort = null;
    }
    if (_homeSuserTimer) {
        clearInterval(_homeSuserTimer);
        _homeSuserTimer = null;
    }
    if (qInput) qInput.value = '';
    if (clearBtn) clearBtn.style.display = 'none';
    if (profileEl) {
        profileEl.style.display = 'none';
        profileEl.innerHTML = '';
    }
    if (statusEl) {
        statusEl.style.color = 'rgba(255,255,255,0.5)';
        statusEl.textContent = 'Type a username or account name to search across your Discord servers as you type.';
    }
    if (resultsEl) {
        resultsEl.innerHTML = `<div style="text-align:center; padding:18px 12px; color:rgba(255,255,255,0.38); font-family:'Space Grotesk',sans-serif; font-size:12px; letter-spacing:0.08em; text-transform:uppercase;">Live user results will appear here while you type (try searching &ldquo;ryu&rdquo;)</div>`;
    }
    if (qInput) qInput.focus();
}

function closeFullUserProfile(containerId) {
    const el = document.getElementById(containerId);
    if (!el) return;
    el.style.display = 'none';
    el.innerHTML = '';
}

function _renderFullUserProfileHtml(data, containerId) {
    const uid = _escapeHtml(data.id);
    const defaultAv = getDefaultDiscordAvatar(data.id);
    const safeAv = _safeHttpsUrl(data.avatar_url) || defaultAv;
    const safeBanner = _safeHttpsUrl(data.banner_url);
    const safeAccent = _safeHexColor(data.accent_color_hex) || 'var(--c1)';
    const displayName = _escapeHtml(data.global_name || data.username || 'Unknown');
    const handle = _escapeHtml(data.handle || (data.username ? `@${data.username}` : ''));
    const pronouns = data.pronouns ? `<span class="sg-tag" style="border-color:rgba(255,255,255,0.28); color:rgba(255,255,255,0.85);">${_escapeHtml(data.pronouns)}</span>` : '';
    const nick = data.guild_nick ? `<span class="sg-tag" style="border-color:var(--c2); color:var(--c2);">NICK: ${_escapeHtml(data.guild_nick)}</span>` : '';
    const botBadge = data.bot ? `<span class="sg-tag" style="border-color:var(--c2); color:var(--c2);">BOT</span>` : '';
    const createdAt = data.created_at ? `<span class="sg-tag">CREATED ${_escapeHtml(data.created_at)}</span>` : '';
    const bioHtml = data.bio
        ? _escapeHtml(data.bio).replace(/\n/g, '<br>')
        : '<span style="color:rgba(255,255,255,0.38); font-style:italic;">No bio set on profile</span>';

    const bannerHtml = safeBanner
        ? `<div style="position:relative; height:112px; background:#0d0d0d; border-bottom:1px solid rgba(255,255,255,0.1); overflow:hidden;">
               <img src="${_escapeHtml(safeBanner)}" alt="Profile Banner" style="width:100%; height:100%; object-fit:cover; display:block;" onerror="this.parentElement.style.height='24px'; this.remove();">
               <div style="position:absolute; inset:0; background:linear-gradient(180deg, rgba(0,0,0,0.08) 0%, rgba(0,0,0,0.62) 100%);"></div>
           </div>`
        : `<div style="height:28px; background:${safeAccent}; opacity:0.85; border-bottom:1px solid rgba(255,255,255,0.08);"></div>`;

    const mutuals = Array.isArray(data.mutual_guilds) ? data.mutual_guilds : [];
    const mutualsHtml = mutuals.length
        ? mutuals.map(g => {
            const gNick = g.nick ? ` · nick: ${_escapeHtml(g.nick)}` : '';
            return `<span class="sg-tag" style="color:rgba(255,255,255,0.82);">${_escapeHtml(g.name || g.id)} [${_escapeHtml(g.id)}]${gNick}</span>`;
        }).join('')
        : '<span style="font-size:11px; color:rgba(255,255,255,0.4);">No mutual servers exposed</span>';

    const conns = Array.isArray(data.connected_accounts) ? data.connected_accounts : [];
    const connsHtml = conns.length
        ? conns.map(c => {
            const ver = c.verified ? ' [VERIFIED]' : '';
            return `<span class="sg-tag" style="border-color:rgba(255,255,255,0.22); color:#fff;">${_escapeHtml(String(c.type || 'link').toUpperCase())}: ${_escapeHtml(c.name || '')}${ver}</span>`;
        }).join('')
        : '';

    if (data && data.id) {
        _cachedUserProfiles[String(data.id)] = data;
    }
    const isSavedProf = _profileVaultSaved.has(String(data.id || ''));
    const isTrackedProf = _profileVaultTracked.has(String(data.id || ''));

    return `
        <div style="background:rgba(255,255,255,0.035); border:1px solid rgba(255,255,255,0.16); border-top:2px solid var(--c2); border-radius:4px; overflow:hidden; position:relative;">
            <button type="button" class="btn btn-ghost-dark" style="position:absolute; top:10px; right:10px; z-index:5; padding:4px 10px; font-size:11px; background:rgba(0,0,0,0.75);" onclick="closeFullUserProfile('${_escapeHtml(containerId)}')">✕ CLOSE</button>
            ${bannerHtml}
            <div style="padding:16px 20px 18px;">
                <div style="display:flex; align-items:flex-end; justify-content:space-between; gap:14px; flex-wrap:wrap; margin-top:${safeBanner ? '-46px' : '0'}; position:relative; z-index:2;">
                    <div style="display:flex; align-items:flex-end; gap:14px; flex-wrap:wrap;">
                        <img src="${_escapeHtml(safeAv)}" alt="${displayName}" style="width:76px; height:76px; border-radius:50%; border:3px solid #0a0a0a; box-shadow:0 0 0 2px var(--c1), 0 8px 24px rgba(0,0,0,0.65); object-fit:cover; background:#111; flex-shrink:0;" onerror="this.onerror=null;this.src='${defaultAv}'">
                        <div style="padding-bottom:2px;">
                            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                                <span style="font-family:'Bebas Neue',sans-serif; font-size:28px; letter-spacing:1.2px; color:#fff; line-height:1;">${displayName}</span>
                                ${botBadge}
                            </div>
                            <div style="font-family:'Space Grotesk',sans-serif; font-size:13px; color:var(--c2); font-weight:700; margin-top:2px;">${handle}</div>
                        </div>
                    </div>
                    <div style="display:flex; gap:8px; flex-wrap:wrap;">
                        <button type="button" class="btn ${isSavedProf ? '' : 'btn-secondary'}" style="padding:6px 12px; font-size:11px;" onclick="saveUserProfileAction('${uid}', this)">${isSavedProf ? 'SAVED PROFILE' : 'SAVE PROFILE'}</button>
                        <button type="button" class="btn ${isTrackedProf ? '' : 'btn-ghost-dark'}" style="padding:6px 12px; font-size:11px; ${isTrackedProf ? 'border-color:#00e676; color:#00e676;' : ''}" onclick="toggleTrackProfileAction('${uid}', this)">${isTrackedProf ? 'TRACKING: ON' : 'TRACK PROFILE'}</button>
                        <button type="button" class="btn btn-ghost-dark" style="padding:6px 12px; font-size:11px;" data-copy="${uid}" onclick="copyTextValue(this.dataset.copy, this)">COPY ID: ${uid}</button>
                    </div>
                </div>

                <div style="display:flex; flex-wrap:wrap; gap:6px; margin-top:12px;">
                    ${pronouns}${nick}${createdAt}
                </div>

                <div style="margin-top:14px; padding-top:12px; border-top:1px solid rgba(255,255,255,0.08); font-family:'Space Grotesk',sans-serif;">
                    <div style="font-size:10px; font-weight:700; letter-spacing:0.12em; text-transform:uppercase; color:rgba(255,255,255,0.45); margin-bottom:5px;">About Me / Bio</div>
                    <div style="font-size:13px; color:rgba(255,255,255,0.9); line-height:1.5; word-break:break-word;">${bioHtml}</div>
                </div>

                <div style="margin-top:14px; padding-top:12px; border-top:1px solid rgba(255,255,255,0.08); font-family:'Space Grotesk',sans-serif;">
                    <div style="font-size:10px; font-weight:700; letter-spacing:0.12em; text-transform:uppercase; color:rgba(255,255,255,0.45); margin-bottom:6px;">Mutual Servers (${mutuals.length})</div>
                    <div style="display:flex; flex-wrap:wrap; gap:6px;">${mutualsHtml}</div>
                </div>

                ${conns.length ? `
                <div style="margin-top:14px; padding-top:12px; border-top:1px solid rgba(255,255,255,0.08); font-family:'Space Grotesk',sans-serif;">
                    <div style="font-size:10px; font-weight:700; letter-spacing:0.12em; text-transform:uppercase; color:rgba(255,255,255,0.45); margin-bottom:6px;">Connected Accounts (${conns.length})</div>
                    <div style="display:flex; flex-wrap:wrap; gap:6px;">${connsHtml}</div>
                </div>` : ''}
            </div>
        </div>`;
}

async function loadFullUserProfile(uid, guildId = '', containerId = 'home-suser-full-profile', triggerBtn = null) {
    const container = document.getElementById(containerId);
    if (!container || !uid) return;
    const cleanUid = String(uid).trim();
    if (!/^\d+$/.test(cleanUid)) return;

    if (_userProfileAbort[containerId]) {
        _userProfileAbort[containerId].abort();
    }
    const ctrl = new AbortController();
    _userProfileAbort[containerId] = ctrl;
    const seq = (_userProfileReqSeq[containerId] = (_userProfileReqSeq[containerId] || 0) + 1);

    container.style.display = 'block';
    container.innerHTML = `<div style="padding:18px; border:1px solid rgba(255,255,255,0.12); background:rgba(255,255,255,0.03); color:var(--c2); font-family:'Space Grotesk',sans-serif; font-size:12px; letter-spacing:0.08em; text-transform:uppercase;">Loading full Discord profile for ${ _escapeHtml(cleanUid) }...</div>`;
    if (triggerBtn) triggerBtn.disabled = true;

    try {
        const gParam = guildId && /^\d+$/.test(String(guildId).trim()) ? `&guild_id=${encodeURIComponent(String(guildId).trim())}` : '';
        const res = await fetch(`/api/discord/user_profile?id=${encodeURIComponent(cleanUid)}${gParam}`, { signal: ctrl.signal });
        let data = {};
        try {
            data = await res.json();
        } catch (_) {
            data = {};
        }
        if (_userProfileReqSeq[containerId] !== seq) return;
        if (!res.ok || !data.ok) {
            container.innerHTML = `<div style="padding:14px 16px; border:1px solid rgba(255,51,51,0.3); background:rgba(255,51,51,0.08); color:var(--c1); font-family:'Space Grotesk',sans-serif; font-size:12px; display:flex; justify-content:space-between; align-items:center; gap:10px;">
                <span>[!] Could not load full profile: ${_escapeHtml(data.error || `HTTP ${res.status}`)}</span>
                <button type="button" class="btn btn-ghost-dark" style="padding:4px 10px; font-size:11px;" onclick="closeFullUserProfile('${_escapeHtml(containerId)}')">✕</button>
            </div>`;
            return;
        }
        container.innerHTML = _renderFullUserProfileHtml(data, containerId);
        container.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (err) {
        if (err && err.name === 'AbortError') return;
        if (_userProfileReqSeq[containerId] !== seq) return;
        container.innerHTML = `<div style="padding:14px 16px; border:1px solid rgba(255,51,51,0.3); background:rgba(255,51,51,0.08); color:var(--c1); font-family:'Space Grotesk',sans-serif; font-size:12px;">[!] ${_escapeHtml(err.message || String(err))}</div>`;
    } finally {
        if (triggerBtn) triggerBtn.disabled = false;
    }
}

function _renderUserSearchResults(list, resultsEl, profileTargetId) {
    if (!resultsEl) return;
    resultsEl.innerHTML = list.map((u, idx) => {
        if (u && u.id) {
            _cachedUserProfiles[String(u.id)] = Object.assign({}, _cachedUserProfiles[String(u.id)] || {}, u);
        }
        const display = u.global_name || u.username || 'Unknown';
        const safeId = _escapeHtml(u.id);
        const defaultAv = getDefaultDiscordAvatar(u.id);
        const safeAv = _safeHttpsUrl(u.avatar_url) || defaultAv;
        const botBadge = u.bot ? '<span class="sg-tag" style="margin-left:6px; border-color:var(--c2); color:var(--c2);">BOT</span>' : '';
        const servers = Array.isArray(u.servers) ? u.servers : [];
        const firstRealGuild = servers.find(s => /^\d+$/.test(String(s.id || '')));
        const guildHint = firstRealGuild ? String(firstRealGuild.id) : '';
        const isSaved = _profileVaultSaved.has(String(u.id || ''));
        const isTracked = _profileVaultTracked.has(String(u.id || ''));
        const serversHtml = servers.map(s => {
            const nick = s.nick ? ` · nick: ${_escapeHtml(s.nick)}` : '';
            const idTag = /^\d+$/.test(String(s.id || '')) ? ` [${_escapeHtml(s.id)}]` : '';
            return `<span class="sg-tag">${_escapeHtml(s.name)}${idTag}${nick}</span>`;
        }).join(' ');
        return `
            <div style="padding:12px 14px; background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.1); border-left:2px solid var(--c1); display:flex; flex-direction:column; gap:8px;">
                <div style="display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap;">
                    <div style="display:flex; align-items:center; gap:12px; min-width:0; flex:1;">
                        <img src="${_escapeHtml(safeAv)}" alt="${_escapeHtml(display)}" style="width:42px; height:42px; border-radius:50%; border:2px solid var(--c1); object-fit:cover; background:#111; flex-shrink:0;" onerror="this.onerror=null;this.src='${defaultAv}'">
                        <div style="min-width:0;">
                            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                                <span style="font-family:'Space Grotesk',sans-serif; font-size:11px; color:rgba(255,255,255,0.4);">#${idx + 1}</span>
                                <span style="font-family:'Space Grotesk',sans-serif; font-weight:700; font-size:14px; color:#fff;">${_escapeHtml(display)}</span>${botBadge}
                                <span style="font-family:'Space Grotesk',sans-serif; font-size:12px; color:var(--c2);">${_escapeHtml(u.handle)}</span>
                            </div>
                            <div style="font-family:'Space Grotesk',sans-serif; font-size:10px; color:rgba(255,255,255,0.42); margin-top:2px;">ID: <span style="font-family:monospace;">${safeId}</span></div>
                        </div>
                    </div>
                    <div style="display:flex; gap:6px; flex-wrap:wrap;">
                        <button type="button" class="btn btn-secondary" style="padding:5px 12px; font-size:11px;" onclick="loadFullUserProfile('${safeId}', '${_escapeHtml(guildHint)}', '${_escapeHtml(profileTargetId)}', this)">FULL PROFILE</button>
                        <button type="button" class="btn btn-ghost-dark" style="padding:5px 10px; font-size:11px;" onclick="saveUserProfileAction('${safeId}', this)">${isSaved ? 'SAVED PROFILE' : 'SAVE PROFILE'}</button>
                        <button type="button" class="btn btn-ghost-dark" style="padding:5px 10px; font-size:11px; ${isTracked ? 'border-color:#00e676; color:#00e676;' : ''}" onclick="toggleTrackProfileAction('${safeId}', this)">${isTracked ? 'TRACKING: ON' : 'TRACK PROFILE'}</button>
                        <button type="button" class="btn btn-ghost-dark" style="padding:5px 10px; font-size:11px;" data-copy="${safeId}" onclick="copyTextValue(this.dataset.copy, this)">COPY ID</button>
                    </div>
                </div>
                ${serversHtml ? `<div style="display:flex; flex-wrap:wrap; gap:5px;">${serversHtml}</div>` : ''}
            </div>`;
    }).join('');
}

function debouncedHomeUserSearch() {
    const queryEl = document.getElementById('home-suser-query');
    const clearBtn = document.getElementById('home-suser-clear-btn');
    const statusEl = document.getElementById('home-suser-status');
    const query = (queryEl?.value || '').trim();
    if (clearBtn) clearBtn.style.display = query ? 'inline-flex' : 'none';
    if (_homeSuserDebounce) clearTimeout(_homeSuserDebounce);
    if (!query) {
        clearHomeUserSearch();
        return;
    }
    if (query.length < 2 && !/^\d+$/.test(query)) {
        if (statusEl) {
            statusEl.style.color = 'rgba(255,255,255,0.5)';
            statusEl.textContent = 'Type at least 2 characters for gentle background search (or press Enter)...';
        }
        return;
    }
    _homeSuserDebounce = setTimeout(() => {
        runHomeUserSearch(false);
    }, 650);
}

async function _runBackgroundSearchFlow({
    scope,
    query,
    statusEl,
    resultsEl,
    profileEl,
    profileTargetId,
    submitBtn,
    ctrl,
    getTimer,
    setTimer,
    getPoll,
    setPoll,
}) {
    const frames = ['|', '/', '-', '\\'];
    let tick = 0;
    if (getTimer()) clearInterval(getTimer());
    const scopeLabel = scope === 'all' ? 'all servers & contacts' : 'server ' + scope;
    if (statusEl) {
        statusEl.style.color = 'var(--c2)';
        statusEl.textContent = `[${frames[0]}] Starting gentle background scan in ${scopeLabel} for "${query}"...`;
    }
    setTimer(setInterval(() => {
        tick++;
        const ch = frames[tick % frames.length];
        if (statusEl && statusEl.textContent.startsWith('[')) {
            statusEl.textContent = statusEl.textContent.replace(/^\[.\]/, `[${ch}]`);
        }
    }, 150));

    const applyPayload = async (data, isFinal) => {
        let list = Array.isArray(data.results) ? data.results : [];
        let totalCount = data.total || list.length;

        if (isFinal && !list.length && /^\d{15,22}$/.test(query)) {
            const upRes = await fetch(`/api/discord/user_profile?id=${encodeURIComponent(query)}`, { signal: ctrl.signal });
            if (!ctrl.signal.aborted && upRes.ok) {
                const upData = await upRes.json();
                if (upData && upData.ok && upData.id) {
                    list = [{
                        id: upData.id,
                        username: upData.username,
                        handle: upData.handle,
                        global_name: upData.global_name,
                        avatar_url: upData.avatar_url,
                        bot: upData.bot,
                        servers: Array.isArray(upData.mutual_guilds) ? upData.mutual_guilds : []
                    }];
                    totalCount = 1;
                    if (profileEl) {
                        profileEl.style.display = 'block';
                        profileEl.innerHTML = _renderFullUserProfileHtml(upData, profileTargetId);
                    }
                }
            }
        }

        if (data.error && !list.length && isFinal) {
            if (statusEl) {
                statusEl.style.color = 'var(--c1)';
                statusEl.textContent = `[!] ${data.error}`;
            }
            if (resultsEl) {
                resultsEl.innerHTML = `<div style="text-align:center; padding:20px 12px; color:var(--c1); font-family:'Space Grotesk',sans-serif; font-size:12px;">${_escapeHtml(data.error)}</div>`;
            }
            return;
        }

        if (statusEl) {
            if (data.pending) {
                const progress = data.total_guilds ? `${data.scanned || 0}/${data.total_guilds} servers` : 'warming contacts & cache';
                statusEl.style.color = 'var(--c2)';
                statusEl.textContent = `[|] Background scan (${progress}) — ${totalCount} match(es) so far...`;
            } else {
                const warn = data.error ? ` — ${data.error}` : (data.errors ? ` (${data.errors} error(s))` : '');
                statusEl.style.color = list.length ? '#fff' : 'var(--c2)';
                statusEl.textContent = `[*] ${totalCount} match(es) in ${data.scope}${warn}`;
            }
        }

        if (list.length) {
            _renderUserSearchResults(list, resultsEl, profileTargetId);
        } else if (isFinal) {
            if (resultsEl) {
                resultsEl.innerHTML = `<div style="text-align:center; padding:20px 12px; color:rgba(255,255,255,0.45); font-family:'Space Grotesk',sans-serif; font-size:12px;">No users matched "${_escapeHtml(query)}". Try another spelling or refresh servers.</div>`;
            }
        }
    };

    try {
        const res = await fetch(`/api/suser?scope=${encodeURIComponent(scope)}&q=${encodeURIComponent(query)}&async=1`, { signal: ctrl.signal });
        let data = {};
        try { data = await res.json(); } catch (_) { data = {}; }
        if (ctrl.signal.aborted) return;

        if (!res.ok || !data.ok) {
            if (getTimer()) { clearInterval(getTimer()); setTimer(null); }
            const errText = data.error || `Search failed (HTTP ${res.status})`;
            const tokenHint = res.status === 401 || /token/i.test(errText)
                ? ' Update your active Discord user token on the Profiles page.'
                : '';
            if (statusEl) {
                statusEl.style.color = 'var(--c1)';
                statusEl.textContent = `[!] ${errText}`;
            }
            if (resultsEl) {
                resultsEl.innerHTML = `<div style="text-align:center; padding:20px 12px; color:var(--c1); font-family:'Space Grotesk',sans-serif; font-size:12px;">${_escapeHtml(errText + tokenHint)}</div>`;
            }
            if (submitBtn) submitBtn.disabled = false;
            return;
        }

        await applyPayload(data, !data.pending);
        if (!data.pending || !data.job_id) {
            if (getTimer()) { clearInterval(getTimer()); setTimer(null); }
            if (submitBtn) submitBtn.disabled = false;
            return;
        }

        const jobId = data.job_id;
        const pollStep = async () => {
            if (ctrl.signal.aborted) return;
            try {
                const stRes = await fetch(`/api/suser/status?job_id=${encodeURIComponent(jobId)}`, { signal: ctrl.signal, cache: 'no-store' });
                if (ctrl.signal.aborted) return;
                if (!stRes.ok) {
                    if (getTimer()) { clearInterval(getTimer()); setTimer(null); }
                    if (submitBtn) submitBtn.disabled = false;
                    return;
                }
                const stData = await stRes.json();
                await applyPayload(stData, !stData.pending);
                if (stData.pending && !ctrl.signal.aborted) {
                    setPoll(setTimeout(pollStep, 1100));
                } else {
                    if (getTimer()) { clearInterval(getTimer()); setTimer(null); }
                    setPoll(null);
                    if (submitBtn) submitBtn.disabled = false;
                }
            } catch (err) {
                if (err && err.name === 'AbortError') return;
                if (getTimer()) { clearInterval(getTimer()); setTimer(null); }
                setPoll(null);
                if (submitBtn) submitBtn.disabled = false;
            }
        };
        setPoll(setTimeout(pollStep, 900));
    } catch (err) {
        if (err && err.name === 'AbortError') return;
        if (getTimer()) { clearInterval(getTimer()); setTimer(null); }
        if (statusEl) {
            statusEl.style.color = 'var(--c1)';
            statusEl.textContent = `[!] Request error: ${err.message || err}`;
        }
        if (resultsEl) {
            resultsEl.innerHTML = `<div style="text-align:center; padding:20px 12px; color:var(--c1); font-family:'Space Grotesk',sans-serif; font-size:12px;">${_escapeHtml(err.message || String(err))}</div>`;
        }
        if (submitBtn) submitBtn.disabled = false;
    }
}

async function runHomeUserSearch(immediate = true) {
    const mode = document.getElementById('home-suser-scope-mode')?.value || 'all';
    const serverId = (document.getElementById('home-suser-server-id')?.value || '').trim();
    const query = (document.getElementById('home-suser-query')?.value || '').trim();
    const statusEl = document.getElementById('home-suser-status');
    const resultsEl = document.getElementById('home-suser-results');
    const profileEl = document.getElementById('home-suser-full-profile');
    const submitBtn = document.getElementById('home-suser-submit-btn');
    const clearBtn = document.getElementById('home-suser-clear-btn');

    if (clearBtn) clearBtn.style.display = query ? 'inline-flex' : 'none';
    if (!query) {
        if (statusEl) {
            statusEl.textContent = '[!] Enter a username, account name, nickname, or user ID.';
            statusEl.style.color = 'var(--c2)';
        }
        return;
    }

    const scope = mode === 'server' ? serverId : mode;
    if (mode === 'server' && !/^\d+$/.test(scope)) {
        if (statusEl) {
            statusEl.textContent = '[!] Enter a valid numeric Discord server ID.';
            statusEl.style.color = 'var(--c1)';
        }
        return;
    }

    if (_homeSuserPoll) { clearTimeout(_homeSuserPoll); _homeSuserPoll = null; }
    if (_homeSuserAbort) _homeSuserAbort.abort();
    const ctrl = new AbortController();
    _homeSuserAbort = ctrl;
    if (immediate && submitBtn) submitBtn.disabled = true;
    if (profileEl) {
        profileEl.style.display = 'none';
        profileEl.innerHTML = '';
    }

    await _runBackgroundSearchFlow({
        scope,
        query,
        statusEl,
        resultsEl,
        profileEl,
        profileTargetId: 'home-suser-full-profile',
        submitBtn: immediate ? submitBtn : null,
        ctrl,
        getTimer: () => _homeSuserTimer,
        setTimer: (v) => { _homeSuserTimer = v; },
        getPoll: () => _homeSuserPoll,
        setPoll: (v) => { _homeSuserPoll = v; },
    });
}

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        const homeProf = document.getElementById('home-suser-full-profile');
        if (homeProf && homeProf.style.display !== 'none') {
            closeFullUserProfile('home-suser-full-profile');
        }
    }
});

function handleEngineState(state, imageUrl) {
    const imgEl = document.getElementById('hero-detected-img');
    const nameEl = document.getElementById('hero-detected-name');

    if (!imgEl) return;

    if (state === 'detected') {
        if (imageUrl) {
            imgEl.src = imageUrl;
            imgEl.style.display = 'block';
            imgEl.style.filter = 'drop-shadow(0 0 20px rgba(0,243,255,0.4))';
        }
        if (nameEl) {
            nameEl.textContent = 'DETECTING WILD POKÉMON...';
            nameEl.style.display = 'block';
        }
    } else if (state === 'identified') {
        let name = imageUrl; // payload is the pokemon name
        if (name) {
            if (nameEl) {
                nameEl.textContent = name.toUpperCase();
                nameEl.style.display = 'block';
            }
            let formattedName = name.toLowerCase().replace(/[^a-z0-9]/g, '');
            // Handle forms for pokemon showdown
            if (formattedName.includes('alolan')) formattedName = formattedName.replace('alolan', '') + 'alola';
            if (formattedName.includes('galarian')) formattedName = formattedName.replace('galarian', '') + 'galar';
            if (formattedName.includes('hisuian')) formattedName = formattedName.replace('hisuian', '') + 'hisui';
            if (formattedName.includes('paldean')) formattedName = formattedName.replace('paldean', '') + 'paldea';

            const animatedSrc = `https://play.pokemonshowdown.com/sprites/ani/${formattedName}.gif`;
            const staticSrc = `https://play.pokemonshowdown.com/sprites/gen5/${formattedName}.png`;
            
            imgEl.src = animatedSrc;
            imgEl.style.display = 'block';
            imgEl.style.filter = 'drop-shadow(0 0 30px var(--c2))';
            
            imgEl.onerror = () => {
                if (imgEl.src !== staticSrc) {
                    imgEl.src = staticSrc;
                }
            };
        }
    } else if (state === 'catch_sent') {
        imgEl.style.filter = 'drop-shadow(0 0 30px var(--c1))';
    } else if (state === 'caught') {
        imgEl.style.filter = 'drop-shadow(0 0 40px #00ff00)';
        if (notificationsEnabled && Notification.permission === 'granted') {
            try {
                new Notification('PROJECT STORMGOD', {
                    body: `Catch attempt complete!`,
                    icon: imgEl.src || '/assets/app_icon.png'
                });
            } catch(e) { console.error(e); }
        }
    } else if (state === 'reset') {
        imgEl.style.display = 'none';
        imgEl.style.filter = 'none';
        if (nameEl) nameEl.style.display = 'none';
        localStorage.removeItem('hero_pokemon_state');
        return;
    }

    try {
        localStorage.setItem('hero_pokemon_state', JSON.stringify({
            state: state,
            imageUrl: imageUrl,
            src: imgEl.src,
            name: nameEl ? nameEl.textContent : '',
            filter: imgEl.style.filter
        }));
    } catch(e) {}
}

function restoreHeroPokemonPreview() {
    try {
        const stored = localStorage.getItem('hero_pokemon_state');
        if (!stored) return;
        const data = JSON.parse(stored);
        const imgEl = document.getElementById('hero-detected-img');
        const nameEl = document.getElementById('hero-detected-name');
        if (imgEl && data.src) {
            imgEl.src = data.src;
            imgEl.style.display = 'block';
            if (data.filter) imgEl.style.filter = data.filter;
        }
        if (nameEl && data.name) {
            nameEl.textContent = data.name;
            nameEl.style.display = 'block';
        }
    } catch(e) {}
}

document.addEventListener('DOMContentLoaded', restoreHeroPokemonPreview);


function renderConfigToInputs() {
    const active = document.activeElement;
    if (active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA')) {
        return; // Prevent focus reset and typing glitches
    }

    const setVal = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.value = val || '';
    };

    setVal('prefix', localConfig.prefix || '.');
    setVal('spam_channel_id', localConfig.spam_channel_id);
    setVal('spam_custom_message', localConfig.spam_custom_message);
    setVal('spam_count', localConfig.spam_count || '0');
    setVal('spam_delay', localConfig.spam_delay || '15.0');

    setVal('osint_http_timeout', localConfig.osint_http_timeout || '10');
    setVal('osint_user_agent', localConfig.osint_user_agent || 'STORMGOD-Module/1.0');
    setVal('text_ascii_width', localConfig.text_ascii_width || '44');
    setVal('lookup_currency', localConfig.lookup_currency || 'usd');
    setVal('lookup_temp_unit', localConfig.lookup_temp_unit || 'c');
    setVal('lookup_default_tz', localConfig.lookup_default_tz || 'UTC');
    setVal('rp_default_type', localConfig.rp_default_type || 'playing');
    setVal('rp_default_text', localConfig.rp_default_text || '');
    setVal('rp_stream_url', localConfig.rp_stream_url || '');
    setVal('profile_avatar_size', localConfig.profile_avatar_size || '1024');
    setVal('translate_target_lang', localConfig.translate_target_lang || 'en');
    setVal('translate_auto_channels', localConfig.translate_auto_channels || '');
    setVal('macros_json', localConfig.macros_json || '');
    setVal('autoreact_json', localConfig.autoreact_json || '');
    setVal('stt_api_url', localConfig.stt_api_url || '');
    setVal('recon_watch_vc_ids', localConfig.recon_watch_vc_ids || '');
    setVal('recon_watch_act_ids', localConfig.recon_watch_act_ids || '');
    setVal('prod_notes_channel', localConfig.prod_notes_channel || '');
    setVal('prod_pomo_minutes', localConfig.prod_pomo_minutes || '25');

    const syncOptSw = (id, key, defVal) => {
        const el = document.getElementById(id);
        if (!el) return;
        const raw = localConfig[key];
        const active = raw === undefined || raw === '' ? Boolean(defVal) : String(raw).toLowerCase() !== 'false';
        el.className = 'toggle-switch' + (active ? ' active' : '');
    };
    syncOptSw('osintHistorySwitch', 'osint_track_history', true);
    syncOptSw('macrosExpandSwitch', 'macros_auto_expand', true);
    syncOptSw('typingHideSwitch', 'typing_hide_all', false);
    syncOptSw('prodCodeRunSwitch', 'prod_allow_code_run', true);

    const activeUserEl = document.getElementById('hero-active-user');
    if (activeUserEl) {
        let targets = localConfig.target_channel || "Global Config";
        let listeners = localConfig.listener_id || "Self";
        activeUserEl.textContent = `Listener: ${listeners} | Target Channels: ${targets}`;
    }

    const pEl = document.getElementById('metric-credits') || document.getElementById('metric-pokecoins');
    if (pEl && (localConfig.credits_balance !== undefined || localConfig.pokecoins_balance !== undefined)) {
        pEl.textContent = parseInt(localConfig.credits_balance || localConfig.pokecoins_balance || 0).toLocaleString();
    }
    
    let listenerRaw = localConfig.listener_id || 'self';
    let listenerIds = listenerRaw.split(',').map(s => s.trim()).filter(s => s);
    selfListenEnabled = listenerIds.includes('self');
    const restrictSwitch = document.getElementById('restrictSwitch');
    if (restrictSwitch) restrictSwitch.className = 'toggle-switch' + (selfListenEnabled ? ' active' : '');
    
    let otherIds = listenerIds.filter(s => s !== 'self');
    setVal('listener_id', otherIds.join(', '));

    if (typeof syncSettingsSwitches === 'function') {
        syncSettingsSwitches();
    }

    loadUserProfiles();
    
    const safeRestActive = localConfig.safe_rest_mode !== 'false';
    const safeRestSwitch = document.getElementById('safeRestSwitch');
    if (safeRestSwitch) safeRestSwitch.className = 'toggle-switch' + (safeRestActive ? ' active' : '');

    notificationsEnabled = localConfig.notifications_enabled === 'true';
    const notifySwitch = document.getElementById('notifySwitch');
    if (notifySwitch) notifySwitch.className = 'toggle-switch' + (notificationsEnabled ? ' active' : '');

    const spamActive = localConfig.spam_enabled === 'true';
    const spamSwitch = document.getElementById('spamSwitch');
    if (spamSwitch) spamSwitch.className = 'toggle-switch' + (spamActive ? ' active' : '');

    const spamInfActive = localConfig.spam_infinity === 'true';
    const spamInfSwitch = document.getElementById('spamInfinitySwitch');
    if (spamInfSwitch) spamInfSwitch.className = 'toggle-switch' + (spamInfActive ? ' active' : '');

    const catchActive = localConfig.farm_enabled !== 'false' && localConfig.catch_enabled !== 'false';
    const catchSwitch = document.getElementById('catchSwitch');
    if (catchSwitch) catchSwitch.className = 'toggle-switch' + (catchActive ? ' active' : '');

    const hfModelStat = document.getElementById('stat-hf-model');
    if (hfModelStat) {
        hfModelStat.textContent = 'Engine: STORM GOD Mode';
    }
}

function toggleSpammer() {
    const nextVal = localConfig.spam_enabled === 'true' ? 'false' : 'true';
    localConfig.spam_enabled = nextVal;
    const switchEl = document.getElementById('spamSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ spam_enabled: nextVal });
}

function toggleSpamInfinity() {
    const nextVal = localConfig.spam_infinity === 'true' ? 'false' : 'true';
    localConfig.spam_infinity = nextVal;
    const switchEl = document.getElementById('spamInfinitySwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ spam_infinity: nextVal });
}

function toggleCatcher() {
    const nextVal = localConfig.catch_enabled !== 'false' ? 'false' : 'true';
    localConfig.catch_enabled = nextVal;
    const switchEl = document.getElementById('catchSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ catch_enabled: nextVal });
}

function toggleImageCatcher() {
    const nextVal = localConfig.image_catch_enabled !== 'false' ? 'false' : 'true';
    localConfig.image_catch_enabled = nextVal;
    const switchEl = document.getElementById('imageCatchSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ image_catch_enabled: nextVal });
}

function appendSystemLog(log) {
    const feed = document.getElementById('log-feed');
    if (feed) {
        const row = document.createElement('div');
        row.className = 'feed-row';
        row.innerHTML = `<span class="feed-time" style="color:var(--c1)">[${_escapeHtml(log && log.time)}]</span> <span class="feed-msg" style="color:rgba(255,255,255,0.7)">${_escapeHtml(log && log.msg)}</span>`;
        feed.appendChild(row);
        feed.scrollTop = feed.scrollHeight;
    }

    // New Stepper Logic matching exact ui
    const fBar = document.getElementById('flow-bar');
    const fDetails = document.getElementById('flow-details');
    const n1 = document.getElementById('flow-node-1');
    const n2 = document.getElementById('flow-node-2');
    const n3 = document.getElementById('flow-node-3');

    if (fBar && fDetails && n1 && n2 && n3) {
        if (log.msg.includes("Spawn detected")) {
            n1.className = 'flow-node-wrapper active-detect';
            n2.className = 'flow-node-wrapper';
            n3.className = 'flow-node-wrapper';
            fBar.style.width = '33%';
            fDetails.textContent = 'Analyzing Spawn Image...';
        } else if (log.msg.includes("Identified:")) {
            let name = log.msg.split("Identified:")[1].split("(")[0].trim();
            let rarity = log.msg.split("(")[1].split(")")[0].trim();
            n1.className = 'flow-node-wrapper active-detect';
            n2.className = 'flow-node-wrapper active-sent';
            n3.className = 'flow-node-wrapper';
            fBar.style.width = '66%';
            fDetails.textContent = `${name.toUpperCase()} (${rarity.toUpperCase()}) — DISPATCHING IN 3s`;
        } else if (log.msg.includes("CATCH sent")) {
            fDetails.textContent = 'Command Transmitted. Awaiting Capture confirmation...';
        } else if (log.msg.includes("Hint received:")) {
            n1.className = 'flow-node-wrapper active-detect';
            n2.className = 'flow-node-wrapper';
            n3.className = 'flow-node-wrapper';
            fBar.style.width = '33%';
            fDetails.textContent = 'Processing STORM GOD Hint...';
        } else if (log.msg.includes("Solved hint as:")) {
            let name = log.msg.split("Solved hint as:")[1].split(".")[0].trim();
            n1.className = 'flow-node-wrapper active-detect';
            n2.className = 'flow-node-wrapper active-sent';
            n3.className = 'flow-node-wrapper';
            fBar.style.width = '66%';
            fDetails.textContent = `${name.toUpperCase()} (HINT) — DISPATCHING CATCH`;
        }
    }
}

function handleNewCaptureLog(log) {
    const exists = structuredCatches.some(s => s.time === log.time && s.name === log.name);
    if (!exists) {
        structuredCatches.push(log);
        if (structuredCatches.length > 200) structuredCatches.shift();
        localStorage.setItem('structuredCatches', JSON.stringify(structuredCatches));
        renderCatchesGallery();
        updateAcquisitionsMetrics();
    }

    const fBar = document.getElementById('flow-bar');
    const fDetails = document.getElementById('flow-details');
    const n1 = document.getElementById('flow-node-1');
    const n2 = document.getElementById('flow-node-2');
    const n3 = document.getElementById('flow-node-3');

    if (fBar && fDetails && n1 && n2 && n3) {
        n1.className = 'flow-node-wrapper active-detect';
        n2.className = 'flow-node-wrapper active-sent';
        n3.className = 'flow-node-wrapper active-caught';
        fBar.style.width = '100%';
        fDetails.textContent = `${log.name.toUpperCase()} (${log.rarity.toUpperCase()}) — ${log.status === 'success' ? 'SUCCESSFULLY SECURED' : 'ACQUISITION FAILED'}`;
    }

    playSound(log.status === 'success' ? 'success' : 'fail');
    showToast(log.status === 'success' ? 'SECURED' : 'FAILED', `${log.name} (${log.rarity})`);

    if (notificationsEnabled && log.status === 'success') {
        const r = log.rarity.toLowerCase();
        if (r === 'rare' || r === 'legendary' || r === 'shiny') {
            new Notification('PROJECT STORMGOD', {
                body: `Successfully caught ${log.name} (${log.rarity})`,
                icon: log.image_url || '/assets/app_icon.png'
            });
        }
    }

    if (fBar && fDetails && n1 && n2 && n3) {
        setTimeout(() => {
            n1.className = 'flow-node-wrapper';
            n2.className = 'flow-node-wrapper';
            n3.className = 'flow-node-wrapper';
            fBar.style.width = '0%';
            fDetails.textContent = 'Awaiting Discord Gate Events...';
            if (window.handleEngineState) handleEngineState('reset');
        }, 8000);
    }
}

function renderCatchesGallery() {
    const container = document.getElementById('catchesGallery');
    if (!container) return;

    const searchInput = document.getElementById('searchPokemon');
    const filterSelect = document.getElementById('filterPokemon');
    
    const search = searchInput ? searchInput.value.toLowerCase() : '';
    const filter = filterSelect ? filterSelect.value : 'all';
    
    container.innerHTML = '';

    let list = [...structuredCatches].reverse();
    if (filter === 'success') {
        list = list.filter(c => c.status === 'success');
    } else if (filter === 'failed') {
        list = list.filter(c => c.status === 'failed');
    }

    if (search) {
        list = list.filter(c => c.name.toLowerCase().includes(search));
    }

    list.forEach(c => {
        const card = document.createElement('div');
        card.className = 'history-card';
        let rarityColor = c.rarity.toLowerCase() === 'common' ? 'rgba(255,255,255,0.4)' : 'var(--c1)';
        
        let cleanName = c.name.toLowerCase().replace(/[^a-z0-9]/g, '');
        let pokeImg = c.name ? `https://img.pokemondb.net/sprites/home/normal/${cleanName}.png` : c.image_url;

        card.innerHTML = `
            <div class="date-badge">${c.time.split(' ')[0]}</div>
            <div class="rarity-badge" style="color: ${rarityColor}; border: 1px solid ${rarityColor};">${c.rarity || 'COM'}</div>
            <div class="card-img-wrap"><img src="${pokeImg}" alt="${c.name}" onerror="this.src='${c.image_url || '/assets/app_icon.png'}'"></div>
            <h3>${c.name}</h3>
            <p>Level ${c.details || '?'}</p>
        `;
        container.appendChild(card);
    });

    if (list.length === 0) {
        container.innerHTML = `<div style="grid-column: 1/-1; color:rgba(255,255,255,0.4); font-style:italic; padding:2rem; text-align:center;">No records found in Pokédex database</div>`;
    }
    
    // rebind cursor listeners for newly added cards
    bindCursorListeners();
}

function updateAcquisitionsMetrics() {
    const sEl = document.getElementById('metric-success');
    const fEl = document.getElementById('metric-failed');
    const rEl = document.getElementById('metric-ratio');
    const rareEl = document.getElementById('metric-rare');
    const heroRareCount = document.getElementById('hero-rare-count');
    const heroRareContainer = document.getElementById('hero-rare-caught-container');

    const successes = structuredCatches.filter(c => c.status === 'success').length;
    const fails = structuredCatches.filter(c => c.status === 'failed').length;
    const total = successes + fails;
    const ratio = total > 0 ? Math.round((successes / total) * 100) : 0;

    const rareCount = structuredCatches.filter(c => c.status === 'success' && c.rarity && (
        c.rarity.toLowerCase().includes('rare') || 
        c.rarity.toLowerCase().includes('shiny') || 
        c.rarity.toLowerCase().includes('legendary') ||
        c.rarity.toLowerCase().includes('mythical')
    )).length;

    if (sEl) sEl.textContent = successes;
    if (fEl) fEl.textContent = fails;
    if (rEl) rEl.textContent = ratio + '%';
    if (rareEl) rareEl.textContent = rareCount;
    if (heroRareCount) heroRareCount.textContent = rareCount;
    if (heroRareContainer && rareCount > 0) heroRareContainer.style.display = 'block';
}

function testAddStructuredLog() {
    const ws = socket;
    if (ws && ws.readyState === WebSocket.OPEN) {
        // Just for local testing if needed
    }
}

function clearHistory() {
    if (confirm("Are you sure you want to clear the entire catch history?")) {
        const ws = socket;
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ type: 'clear_history' }));
        } else {
            fetch('/api/history/clear', { method: 'POST' })
                .then(() => {
                    _handleLiveFrame({ type: 'history_cleared' });
                })
                .catch(() => {});
        }
    }
}

async function pushConfig(patch = null) {
    const payloadData = (patch && typeof patch === 'object') ? patch : localConfig;
    try {
        const res = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payloadData)
        });
        if (res.ok) {
            const payload = await res.json();
            if (payload && payload.config) {
                localConfig = payload.config;
            }
            return true;
        }
        console.error("HTTP pushConfig failed:", res.status);
    } catch (e) {
        console.error("HTTP pushConfig error:", e);
    }
    if (socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'update_config', data: payloadData }));
        return true;
    }
    return false;
}

function saveCredentialsSettings() {
    playSound('click');
    const getVal = (id) => {
        const el = document.getElementById(id);
        return el ? el.value.trim() : null;
    };

    const patch = {};
    const hfToken = getVal('huggingface_token');
    const hfModel = getVal('huggingface_model');
    const prefix = getVal('prefix');

    if (hfToken !== null) patch.huggingface_token = hfToken;
    if (hfModel !== null) patch.huggingface_model = hfModel;
    if (prefix !== null) patch.prefix = prefix || '.';

    const spamChannel = getVal('spam_channel_id');
    const spamCustom = getVal('spam_custom_message');
    const spamCount = getVal('spam_count');
    const spamDelay = getVal('spam_delay');

    if (spamChannel !== null) patch.spam_channel_id = spamChannel;
    if (spamCustom !== null) patch.spam_custom_message = spamCustom;
    if (spamCount !== null) patch.spam_count = spamCount;
    if (spamDelay !== null) patch.spam_delay = spamDelay;

    const extraKeys = [
        'osint_http_timeout', 'osint_user_agent', 'text_ascii_width',
        'lookup_currency', 'lookup_temp_unit', 'lookup_default_tz',
        'rp_default_type', 'rp_default_text', 'rp_stream_url',
        'profile_avatar_size', 'translate_target_lang', 'translate_auto_channels',
        'macros_json', 'autoreact_json', 'stt_api_url', 'stt_api_key',
        'recon_watch_vc_ids', 'recon_watch_act_ids', 'prod_notes_channel', 'prod_pomo_minutes'
    ];
    for (const ek of extraKeys) {
        const val = getVal(ek);
        if (val !== null) {
            if (ek === 'stt_api_key' && val === '') continue;
            patch[ek] = val;
        }
    }

    Object.assign(localConfig, patch);
    pushConfig(patch).then(ok => {
        showToast(ok ? 'CREDENTIALS' : 'ERROR', ok ? 'Settings synchronized successfully.' : 'Failed to save settings.');
    });
}

function toggleNotifications() {
    if (Notification.permission === 'granted') {
        notificationsEnabled = !notificationsEnabled;
        updateNotifyToggle();
    } else {
        requestNotif().then(() => {
            updateNotifyToggle();
        });
    }
}

function updateNotifyToggle() {
    const nextVal = notificationsEnabled ? 'true' : 'false';
    localConfig.notifications_enabled = nextVal;
    const switchEl = document.getElementById('notifySwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (notificationsEnabled ? ' active' : '');
    playSound(notificationsEnabled ? 'toggle-on' : 'toggle-off');
    pushConfig({ notifications_enabled: nextVal });
}

function toggleMusicEngine() {
    const nextVal = localConfig.music_enabled !== 'false' ? 'false' : 'true';
    localConfig.music_enabled = nextVal;
    const switchEl = document.getElementById('musicSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ music_enabled: nextVal });
}

function toggleSnipeEngine() {
    const nextVal = localConfig.snipe_enabled !== 'false' ? 'false' : 'true';
    localConfig.snipe_enabled = nextVal;
    const switchEl = document.getElementById('snipeSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ snipe_enabled: nextVal });
}

function toggleAutoReplyEngine() {
    const nextVal = localConfig.autoreply_enabled !== 'false' ? 'false' : 'true';
    localConfig.autoreply_enabled = nextVal;
    const switchEl = document.getElementById('autoreplySwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ autoreply_enabled: nextVal });
}

function toggleVCMusicEngine() {
    const nextVal = localConfig.vcmusic_enabled !== 'false' ? 'false' : 'true';
    localConfig.vcmusic_enabled = nextVal;
    const switchEl = document.getElementById('vcmusicSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ vcmusic_enabled: nextVal });
}

function toggleAFKEngine() {
    const nextVal = localConfig.afk_enabled === 'true' ? 'false' : 'true';
    localConfig.afk_enabled = nextVal;
    const switchEl = document.getElementById('afkSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ afk_enabled: nextVal });
}

function getEffectiveAccessMode() {
    const mode = String((localConfig && localConfig.access_mode) || '').trim().toLowerCase();
    if (mode === 'public' || mode === 'private') return mode;
    const rawL = String((localConfig && localConfig.listener_id) || '').trim().toLowerCase();
    return ['*', 'all', 'public'].includes(rawL) ? 'public' : 'private';
}

function syncAccessModeUI() {
    const mode = getEffectiveAccessMode();
    const isPub = mode === 'public';
    document.querySelectorAll('.sg-access-mode-badge').forEach(el => {
        el.textContent = isPub ? 'PUBLIC (EVERYONE)' : 'PRIVATE (SELF ONLY)';
        el.style.color = isPub ? '#00e676' : 'var(--c2)';
    });
    document.querySelectorAll('.sg-access-mode-desc').forEach(el => {
        el.textContent = isPub
            ? 'Public: Everyone (non-bots) can use commands like .help, .mplay, .extract, .suser, .vmsg. Owner-only: .purge, .prefix, .mode.'
            : 'Private: Only you & listed allowed IDs can run commands.';
    });
    document.querySelectorAll('.sg-access-private-btn').forEach(btn => {
        btn.style.borderColor = !isPub ? 'var(--c2)' : 'rgba(255,255,255,0.2)';
        btn.style.background = !isPub ? 'rgba(255,204,0,0.16)' : 'transparent';
        btn.style.color = !isPub ? '#fff' : 'rgba(255,255,255,0.6)';
    });
    document.querySelectorAll('.sg-access-public-btn').forEach(btn => {
        btn.style.borderColor = isPub ? '#00e676' : 'rgba(255,255,255,0.2)';
        btn.style.background = isPub ? 'rgba(0,230,118,0.16)' : 'transparent';
        btn.style.color = isPub ? '#00e676' : 'rgba(255,255,255,0.6)';
    });
}

async function setAccessMode(mode) {
    const next = String(mode || '').toLowerCase() === 'public' ? 'public' : 'private';
    playSound(next === 'public' ? 'toggle-on' : 'toggle-off');
    localConfig.access_mode = next;
    syncAccessModeUI();
    const ok = await pushConfig({ access_mode: next });
    showToast(ok ? 'ACCESS MODE' : 'ERROR', ok ? `Command access set to ${next.toUpperCase()}.` : 'Failed to update access mode.');
}

function syncSettingsSwitches() {
    const setSw = (id, active) => {
        const el = document.getElementById(id);
        if (el) el.className = 'toggle-switch' + (active ? ' active' : '');
    };
    setSw('musicSwitch', localConfig.music_enabled !== 'false');
    setSw('snipeSwitch', localConfig.snipe_enabled !== 'false');
    setSw('autoreplySwitch', localConfig.autoreply_enabled !== 'false');
    setSw('vcmusicSwitch', localConfig.vcmusic_enabled !== 'false');
    setSw('afkSwitch', localConfig.afk_enabled === 'true');
    syncAccessModeUI();
}


function toggleSafeRestMode() {
    const currentlyActive = localConfig.safe_rest_mode !== 'false';
    const nextVal = currentlyActive ? 'false' : 'true';
    localConfig.safe_rest_mode = nextVal;
    const switchEl = document.getElementById('safeRestSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    pushConfig({ safe_rest_mode: nextVal });
    showToast('SAFE SYNC', nextVal === 'true' ? 'Gateway-only server sync ON (anti-logout).' : 'Manual REST fallback unlocked.');
}

let selfListenEnabled = false;

function toggleRestrictSelf() {
    selfListenEnabled = !selfListenEnabled;
    const switchEl = document.getElementById('restrictSwitch');
    if (switchEl) switchEl.className = 'toggle-switch' + (selfListenEnabled ? ' active' : '');
    playSound(selfListenEnabled ? 'toggle-on' : 'toggle-off');
    
    const input = document.getElementById('listener_id');
    let ids = input ? input.value.trim().split(',').map(s => s.trim()).filter(s => s && s !== 'self') : [];
    
    let configIds = [...ids];
    if (selfListenEnabled) configIds.unshift('self');
    
    const nextListeners = configIds.join(',');
    localConfig.listener_id = nextListeners;
    pushConfig({ listener_id: nextListeners });
}

async function loadUserProfiles() {
    const input = document.getElementById('listener_id');
    const container = document.getElementById('user-profiles-container');
    if (!input || !container) return;
    
    let rawStr = input.value.trim();
    let ids = rawStr.split(',').map(s => s.trim()).filter(s => s && s !== 'self');
    
    if (ids.length > 3) {
        showToast('SYSTEM', 'Maximum 3 users allowed.');
        ids = ids.slice(0, 3);
        input.value = ids.join(', ');
    }
    
    let configIds = [...ids];
    if (selfListenEnabled) configIds.unshift('self');
    
    const nextListeners = configIds.join(',');
    if (localConfig.listener_id !== nextListeners) {
        localConfig.listener_id = nextListeners;
        pushConfig({ listener_id: nextListeners });
    }
    
    if (ids.length === 0) {
        container.innerHTML = '';
        return;
    }
    
    if (_userProfilesBatchAbort) {
        try { _userProfilesBatchAbort.abort(); } catch (_) {}
    }
    const batchCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    _userProfilesBatchAbort = batchCtrl;

    container.innerHTML = '<div style="font-size:12px; color:var(--c1);">Loading...</div>';

    let html = '';
    for (let i = 0; i < ids.length; i++) {
        const uid = ids[i];
        if (batchCtrl && batchCtrl.signal.aborted) return;
        try {
            const reqOpts = batchCtrl ? { signal: batchCtrl.signal } : {};
            const r = await fetchWithTimeout(`/api/discord/user?id=${encodeURIComponent(uid)}`, reqOpts, 8000);
            if (r.ok) {
                const data = await r.json();
                if (data.id) {
                    const avatarUrl = data.avatar ? `https://cdn.discordapp.com/avatars/${data.id}/${data.avatar}.png` : '/assets/app_icon.png';
                    html += `<div style="display:flex; align-items:center; gap:5px; background:rgba(255,255,255,0.1); padding:5px 10px; border-radius:4px;"><img src="${_escapeHtml(avatarUrl)}" style="width:24px; height:24px; border-radius:50%;"> <span style="font-size:12px;">${_escapeHtml(data.username)}</span></div>`;
                } else {
                    html += `<div style="display:flex; align-items:center; gap:5px; background:rgba(255,255,255,0.1); padding:5px 10px; border-radius:4px;"><span style="font-size:12px; color:#ff3333;">Invalid ID: ${_escapeHtml(uid)}</span></div>`;
                }
            }
            if (i + 1 < ids.length) {
                await new Promise(resolve => setTimeout(resolve, 250));
            }
        } catch (e) {
            if (e && e.name === 'AbortError') return;
            html += `<div style="font-size:12px;">Error: ${_escapeHtml(uid)}</div>`;
        }
    }
    if (batchCtrl && batchCtrl.signal.aborted) return;
    container.innerHTML = html;
    syncAccessModeUI();
}

let loadedGuilds = [];
let checkedGuilds = [];
let checkedChannels = [];
let activeTargetInput = '';
let activeTargetContainer = '';

let activeTargetToken = '';
let activeTargetSlot = null;

async function loadDiscordServers(inputId, containerId, token = '', slotIdx = null, forceRest = false) {
    activeTargetInput = inputId;
    activeTargetContainer = containerId;
    activeTargetToken = token;
    activeTargetSlot = slotIdx;
    
    const container = document.getElementById(containerId);
    if (!container) return;
    if (_serversLoadInFlight[containerId]) return;
    _serversLoadInFlight[containerId] = true;
    
    container.style.display = 'flex';
    container.innerHTML = `<div style="font-size:12px; color:var(--c1);">${forceRest ? 'Fetching servers via session REST...' : 'Loading servers safely from Gateway cache...'}</div>`;
    
    try {
        const params = [];
        if (token) params.push('token=' + encodeURIComponent(token));
        else if (slotIdx) params.push('slot=' + encodeURIComponent(slotIdx));
        if (forceRest) params.push('refresh=1&force_rest=1');
        const url = '/api/discord/guilds' + (params.length ? '?' + params.join('&') : '');
        
        const r = await fetchWithTimeout(url, {}, 12000);
        if (r.ok) {
            const data = await r.json();
            if (Array.isArray(data)) {
                loadedGuilds = data;
                renderServersUI();
            } else {
                const safeRetryBtn = (data && data.safe_mode)
                    ? `<button type="button" class="btn btn-ghost-dark" style="margin-top:8px; padding:4px 10px; font-size:11px; border-color:var(--c2); color:var(--c2);" onclick="loadDiscordServers('${_escapeHtml(inputId)}', '${_escapeHtml(containerId)}', '${_escapeHtml(token)}', ${slotIdx === null ? 'null' : Number(slotIdx)}, true)">Force REST Once</button>`
                    : '';
                container.innerHTML = `<div style="font-size:12px; color:#ff3333;">${_escapeHtml(data.error || 'Failed to load servers. Check Token.')}${safeRetryBtn}</div>`;
            }
        } else {
            container.innerHTML = `<div style="font-size:12px; color:#ff3333;">Failed to load servers (HTTP ${r.status}).</div>`;
        }
    } catch (e) {
        container.innerHTML = `<div style="font-size:12px; color:#ff3333;">${e && e.name === 'AbortError' ? 'Timed out waiting for server list.' : 'Error fetching servers.'}</div>`;
    } finally {
        _serversLoadInFlight[containerId] = false;
    }
}

function renderServersUI() {
    const container = document.getElementById(activeTargetContainer);
    if (!container) return;
    
    // Parse existing selections from config
    const currentVal = document.getElementById(activeTargetInput).value || localConfig[activeTargetInput] || '';
    const currentList = currentVal.split(',').map(s => s.trim()).filter(s => s);
    checkedGuilds = [];
    checkedChannels = [];
    currentList.forEach(id => {
        if (loadedGuilds.find(g => g.id === id)) {
            checkedGuilds.push(id);
        } else {
            checkedChannels.push(id);
        }
    });

    let html = '';
    loadedGuilds.forEach(g => {
        const iconUrl = g.icon ? `https://cdn.discordapp.com/icons/${g.id}/${g.icon}.png` : '/assets/app_icon.png';
        const isChecked = checkedGuilds.includes(g.id) ? 'checked' : '';
        
        html += `
            <div style="background:rgba(0,0,0,0.5); padding:12px 16px; border:1px solid rgba(255,255,255,0.08); border-radius:6px; font-family:'Space Grotesk', sans-serif;">
                <div style="display:flex; align-items:center; justify-content:space-between;">
                    <div style="display:flex; align-items:center; gap:12px;">
                        <img src="${iconUrl}" style="width:28px; height:28px; border-radius:50%; border:1px solid rgba(255,255,255,0.2);">
                        <span style="font-size:14px; font-weight:700; color:#fff;">${g.name}</span>
                    </div>
                    <div style="display:flex; align-items:center; gap:12px;">
                        <label for="guild_${g.id}" style="font-size:12px; cursor:pointer; color:rgba(255,255,255,0.8); display:flex; align-items:center; gap:6px;">
                            <input type="checkbox" id="guild_${g.id}" ${isChecked} onchange="toggleGuild('${g.id}')"> Select Entire Server
                        </label>
                        <button type="button" class="btn btn-ghost-dark" style="padding:4px 12px; font-size:11px;" onclick="loadGuildChannels('${g.id}')">View Channels ↴</button>
                    </div>
                </div>
                <div id="channels_${g.id}" style="margin-top:10px; margin-left:36px; display:none; flex-direction:column; gap:6px;"></div>
            </div>
        `;
    });
    
    container.innerHTML = html;
    syncAccessModeUI();
}

async function loadGuildChannels(guildId) {
    const cContainer = document.getElementById(`channels_${guildId}`);
    if (!cContainer) return;
    
    if (cContainer.style.display === 'flex') {
        cContainer.style.display = 'none';
        return;
    }
    
    cContainer.style.display = 'flex';
    if (cContainer.innerHTML !== '' && !cContainer.dataset.retryable) return; // Already loaded
    if (_channelsLoadInFlight[guildId]) return;
    _channelsLoadInFlight[guildId] = true;
    delete cContainer.dataset.retryable;
    
    cContainer.innerHTML = '<span style="font-size:12px; color:var(--c1);">Loading...</span>';
    
    try {
        let url = `/api/discord/channels?guild_id=${encodeURIComponent(guildId)}`;
        if (activeTargetToken) url += '&token=' + encodeURIComponent(activeTargetToken);
        else if (activeTargetSlot) url += '&slot=' + encodeURIComponent(activeTargetSlot);
        
        const r = await fetchWithTimeout(url, {}, 10000);
        if (r.ok) {
            const data = await r.json();
            if (Array.isArray(data)) {
                let html = '';
                data.filter(c => c.type === 0).forEach(c => { // Only text channels
                    const isChecked = checkedChannels.includes(c.id) ? 'checked' : '';
                    html += `
                        <div style="display:flex; align-items:center; gap:5px;">
                            <input type="checkbox" id="chan_${c.id}" ${isChecked} onchange="toggleChannel('${c.id}')">
                            <label for="chan_${c.id}" style="font-size:12px; cursor:pointer;">#${_escapeHtml(c.name)}</label>
                        </div>
                    `;
                });
                cContainer.innerHTML = html || '<span style="font-size:12px; color:rgba(255,255,255,0.4);">No text channels found.</span>';
            } else {
                cContainer.dataset.retryable = '1';
                cContainer.innerHTML = `<span style="font-size:12px; color:#ff3333;">${_escapeHtml(data.error || 'Failed to load channels.')}</span>`;
            }
        } else {
            cContainer.dataset.retryable = '1';
            cContainer.innerHTML = `<span style="font-size:12px; color:#ff3333;">Failed to load channels (HTTP ${r.status}).</span>`;
        }
    } catch (e) {
        cContainer.dataset.retryable = '1';
        cContainer.innerHTML = '<span style="font-size:12px; color:#ff3333;">Timed out / Failed</span>';
    } finally {
        _channelsLoadInFlight[guildId] = false;
    }
}

function toggleGuild(guildId) {
    const cb = document.getElementById(`guild_${guildId}`);
    if (cb.checked) {
        if (checkedGuilds.length >= 5) {
            showToast('LIMIT', 'Maximum 5 servers allowed.');
            cb.checked = false;
            return;
        }
        checkedGuilds.push(guildId);
    } else {
        checkedGuilds = checkedGuilds.filter(id => id !== guildId);
    }
    saveChannelsToConfig();
}

function toggleChannel(channelId) {
    const cb = document.getElementById(`chan_${channelId}`);
    if (cb.checked) {
        if (checkedChannels.length >= 10) {
            showToast('LIMIT', 'Maximum 10 channels allowed.');
            cb.checked = false;
            return;
        }
        checkedChannels.push(channelId);
    } else {
        checkedChannels = checkedChannels.filter(id => id !== channelId);
    }
    saveChannelsToConfig();
}

function saveChannelsToConfig() {
    const combined = [...checkedGuilds, ...checkedChannels].join(',');
    const inputEl = document.getElementById(activeTargetInput);
    if (inputEl) inputEl.value = combined;
}


/* ══ DYNAMIC PROFILES LOGIC ══ */
const _profileReqSeq = {};
const _profileSnapshotBySlot = {};

const DISCORD_STATUS_META = {
    online: { label: 'Online', color: '#00e676' },
    idle: { label: 'Idle', color: '#FFCC00' },
    dnd: { label: 'Do Not Disturb', color: '#ff3333' },
    invisible: { label: 'Invisible', color: '#747f8d' }
};

function isConfiguredToken(tok) {
    const clean = normalizeTokenInput(tok);
    return Boolean(clean && clean !== 'YOUR_TOKEN_HERE');
}

function getDefaultDiscordAvatar(uid) {
    try {
        if (uid && /^\d+$/.test(String(uid))) {
            const idx = Number((BigInt(uid) >> 22n) % 6n);
            return `https://cdn.discordapp.com/embed/avatars/${idx}.png`;
        }
    } catch (_) {}
    return 'https://cdn.discordapp.com/embed/avatars/0.png';
}

function _renderProfileMgmtPanel(idx, profileData = null) {
    const curStatus = (profileData && profileData.presence_status) || 'online';
    const curCustom = (profileData && profileData.custom_status && profileData.custom_status.text) || '';
    const curBio = (profileData && profileData.bio) || '';
    const statusButtons = ['online', 'idle', 'dnd', 'invisible'].map(st => {
        const meta = DISCORD_STATUS_META[st];
        const active = curStatus === st;
        const border = active ? meta.color : 'rgba(255,255,255,0.16)';
        const bg = active ? 'rgba(255,255,255,0.12)' : 'rgba(255,255,255,0.03)';
        const txtCol = active ? '#fff' : 'rgba(255,255,255,0.7)';
        return `<button type="button" class="btn btn-ghost-dark" style="padding:6px 10px; font-size:11px; letter-spacing:0.08em; border-color:${border}; background:${bg}; color:${txtCol}; display:inline-flex; align-items:center; gap:6px;" onclick="setAccountPresence(${idx}, '${st}')"><span style="width:8px; height:8px; border-radius:50%; background:${meta.color}; display:inline-block;"></span>${meta.label}</button>`;
    }).join('');

    return `
        <div style="margin-bottom:15px; padding:12px 16px; background:rgba(255,255,255,0.03); border-radius:6px; border:1px solid rgba(255,255,255,0.08); font-family:'Space Grotesk', sans-serif;">
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:8px;">
                <span style="font-size:11px; color:rgba(255,255,255,0.65); text-transform:uppercase; letter-spacing:1px;">Command Privacy Mode</span>
                <span class="sg-access-mode-badge" style="font-size:10px; font-weight:700; color:var(--c2);">PRIVATE</span>
            </div>
            <div style="display:flex; gap:8px; margin-bottom:14px;">
                <button type="button" class="btn sg-access-private-btn" style="flex:1; padding:6px 10px; font-size:12px;" onclick="setAccessMode('private')">PRIVATE</button>
                <button type="button" class="btn btn-ghost-dark sg-access-public-btn" style="flex:1; padding:6px 10px; font-size:12px;" onclick="setAccessMode('public')">PUBLIC</button>
            </div>
            <span style="font-size:11px; color:rgba(255,255,255,0.65); display:block; margin-bottom:8px; text-transform:uppercase; letter-spacing:1px;">Discord Status Management</span>
            <div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:12px;">${statusButtons}</div>
            <div style="display:flex; gap:8px; margin-bottom:10px; flex-wrap:wrap;">
                <input type="text" id="prof_custom_status_${idx}" value="${_escapeHtml(curCustom)}" placeholder="Custom status text..." style="flex:1; min-width:160px; margin-bottom:0; padding:8px 10px; font-size:12px;">
                <button type="button" class="btn btn-secondary" style="padding:6px 12px; font-size:12px;" onclick="saveAccountCustomStatus(${idx}, false)">Set Status</button>
                <button type="button" class="btn btn-ghost-dark" style="padding:6px 10px; font-size:12px;" onclick="saveAccountCustomStatus(${idx}, true)">Clear</button>
            </div>
            <div>
                <label for="prof_bio_${idx}" style="font-size:11px; color:rgba(255,255,255,0.55); display:block; margin-bottom:4px; text-transform:uppercase; letter-spacing:0.8px;">Bio (About Me)</label>
                <div style="display:flex; gap:8px; align-items:flex-start; flex-wrap:wrap;">
                    <textarea id="prof_bio_${idx}" rows="2" maxlength="190" placeholder="Enter Discord bio..." style="flex:1; min-width:180px; background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.12); color:#fff; padding:8px 10px; font-family:'Space Grotesk', sans-serif; font-size:12px; resize:vertical; outline:none;">${_escapeHtml(curBio)}</textarea>
                    <button type="button" class="btn" style="padding:8px 14px; font-size:12px;" onclick="saveAccountBio(${idx})">Save Bio</button>
                </div>
            </div>
        </div>
    `;
}

async function renderDynamicProfiles(force = false) {
    const container = document.getElementById('profiles-container');
    if (!container) return;

    // Prevent overwriting if user is currently editing an account form
    if (!force && container.querySelector('[id^="edit_token_"]')) {
        return;
    }

    let html = '';
    let accountCount = 0;

    const accounts = [
        { idx: 1, token: localConfig.token, configured: Boolean(localConfig.token_configured), status: localConfig.token_status || 'enabled', channels: localConfig.pokemon_channel, afk: localConfig.afk_msg1 },
        { idx: 2, token: localConfig.token2, configured: Boolean(localConfig.token2_configured), status: localConfig.token_status2 || 'enabled', channels: localConfig.pokemon_channel2, afk: localConfig.afk_msg2 }
    ];

    const profKey = JSON.stringify(accounts);
    if (!force && profKey === _lastRenderedProfilesKey && (container.querySelector('[id^="profile-card-"]') || container.querySelector('[onclick*="showEditAccountForm"]'))) {
        return;
    }
    _lastRenderedProfilesKey = profKey;

    for (const acc of accounts) {
        if (isConfiguredToken(acc.token) || acc.configured) {
            accountCount++;
            
            // Profile Card View
            const isActive = acc.status === 'enabled';
            
            let channelsHtml = '<span style="color:rgba(255,255,255,0.3); font-style:italic;">No channels selected</span>';
            if (acc.channels && acc.channels.trim() !== '') {
                const list = acc.channels.split(',').map(s => s.trim()).filter(s => s);
                channelsHtml = list.map(c => `<span style="display:inline-block; background:rgba(204,0,0,0.15); border:1px solid rgba(204,0,0,0.4); color:#fff; padding:3px 8px; border-radius:4px; font-size:11px; font-family:monospace; margin:2px;">#${_escapeHtml(c)}</span>`).join(' ');
            }

            const snap = _profileSnapshotBySlot[acc.idx] || null;

            html += `
            <div class="card" id="profile-card-${acc.idx}">
                <div class="card-num">ACC_${acc.idx}</div>
                <div class="card-icon">${acc.idx === 1 ? '◈' : '◎'}</div>
                <h3 style="color:${acc.idx === 1 ? 'var(--c1)' : 'var(--c2)'}; font-family:'Bebas Neue', sans-serif;">Account ${acc.idx}</h3>
                
                <div id="prof-display-${acc.idx}" style="margin-bottom:20px; min-height:80px;">
                    <div style="font-size:12px; color:rgba(255,255,255,0.5); font-family:'Space Grotesk', sans-serif;">Loading Profile...</div>
                </div>

                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:15px; padding:12px 16px; background:rgba(255,255,255,0.03); border-radius:6px; border:1px solid rgba(255,255,255,0.05); font-family:'Space Grotesk', sans-serif;">
                    <div>
                        <span style="font-size:11px; color:rgba(255,255,255,0.6); display:block; margin-bottom:2px; text-transform:uppercase; letter-spacing:1px;">Engine Status</span>
                        <span style="font-size:14px; font-weight:bold; color:${isActive ? '#00ff00' : '#ff3333'};">${isActive ? 'RUNNING' : 'HOLD'}</span>
                    </div>
                    <div class="toggle-switch ${isActive ? 'active' : ''}" onclick="toggleAccountStatus(${acc.idx})">
                        <div class="toggle-thumb"></div>
                    </div>
                </div>

                <div id="prof-mgmt-${acc.idx}">${_renderProfileMgmtPanel(acc.idx, snap)}</div>

                <div style="margin-bottom:15px;">
                    <span style="font-size:11px; font-family:'Space Grotesk', sans-serif; color:rgba(255,255,255,0.6); display:block; margin-bottom:6px; text-transform:uppercase; letter-spacing:1px;">Target Channels</span>
                    <div style="font-size:12px; background:rgba(0,0,0,0.5); padding:10px; border-radius:6px; border:1px solid rgba(255,255,255,0.05); min-height:40px; display:flex; flex-wrap:wrap; align-items:center; word-break:break-all;">
                        ${channelsHtml}
                    </div>
                </div>

                <div style="display:flex; gap:15px; margin-top:20px;">
                    <button type="button" class="btn" style="flex:1;" onclick="showEditAccountForm(${acc.idx})">Edit Account</button>
                    <button type="button" class="btn btn-danger" style="flex:1;" onclick="deleteAccount(${acc.idx})">Delete Account</button>
                </div>
            </div>`;
        }
    }

    if (accountCount < 2) {
        const nextIdx = (isConfiguredToken(accounts[0].token) || accounts[0].configured) ? 2 : 1;
        html += `
        <div class="card" style="display:flex; flex-direction:column; align-items:center; justify-content:center; border: 2px dashed rgba(255,255,255,0.2); background:transparent; cursor:pointer;" onclick="showEditAccountForm(${nextIdx}, true)">
            <div style="font-size:40px; color:rgba(255,255,255,0.5); margin-bottom:10px;">+</div>
            <h3 style="color:rgba(255,255,255,0.5); font-family:'Bebas Neue', sans-serif;">Add Account ${nextIdx}</h3>
        </div>`;
    }

    container.innerHTML = html;
    syncAccessModeUI();

    // Fetch and inject profile data
    for (const acc of accounts) {
        if (isConfiguredToken(acc.token) || acc.configured) {
            fetchAndInjectProfileData(acc.token, `prof-display-${acc.idx}`, acc.idx);
        }
    }
}

function normalizeTokenInput(raw) {
    let tok = String(raw || '').trim();
    while (tok.length >= 2 && ((tok[0] === '"' && tok[tok.length - 1] === '"') || (tok[0] === "'" && tok[tok.length - 1] === "'"))) {
        tok = tok.slice(1, -1).trim();
    }
    if (tok.toLowerCase().startsWith('authorization:')) {
        tok = tok.slice('authorization:'.length).trim();
        while (tok.length >= 2 && ((tok[0] === '"' && tok[tok.length - 1] === '"') || (tok[0] === "'" && tok[tok.length - 1] === "'"))) {
            tok = tok.slice(1, -1).trim();
        }
    }
    return tok.replace(/[\r\n]+/g, '').trim();
}

async function fetchAndInjectProfileData(token, containerId, slotIdx = null) {
    const container = document.getElementById(containerId);
    if (!container) return;
    token = normalizeTokenInput(token);
    const cfgFlagKey = slotIdx === 1 ? 'token_configured' : (slotIdx ? `token${slotIdx}_configured` : '');
    const hasServerToken = Boolean(slotIdx && localConfig && localConfig[cfgFlagKey]);
    const seq = (_profileReqSeq[containerId] = (_profileReqSeq[containerId] || 0) + 1);
    if ((!token || token === 'YOUR_TOKEN_HERE') && !hasServerToken) {
        container.innerHTML = '<div style="font-size:12px; color:rgba(255,255,255,0.4); font-family:\'Space Grotesk\', sans-serif;">No Token Configured</div>';
        return;
    }

    container.innerHTML = '<div style="font-size:12px; color:rgba(255,255,255,0.5); font-family:\'Space Grotesk\', sans-serif;">Fetching Discord Profile...</div>';
    if (_profileFetchAbort[containerId]) {
        try { _profileFetchAbort[containerId].abort(); } catch (_) {}
    }
    const pfCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    _profileFetchAbort[containerId] = pfCtrl;

    try {
        const meUrl = (token && token !== 'YOUR_TOKEN_HERE')
            ? `/api/discord/me?token=${encodeURIComponent(token)}`
            : `/api/discord/me?slot=${encodeURIComponent(slotIdx)}`;
        const r = await fetchWithTimeout(meUrl, pfCtrl ? { signal: pfCtrl.signal } : {}, 10000);
        let data = {};
        try {
            data = await r.json();
        } catch (_) {
            data = {};
        }
        if (_profileReqSeq[containerId] !== seq) return;
        const liveContainer = document.getElementById(containerId);
        if (!liveContainer) return;

        if (r.ok && data.id) {
            if (slotIdx !== null) {
                _profileSnapshotBySlot[slotIdx] = data;
                const mgmtEl = document.getElementById(`prof-mgmt-${slotIdx}`);
                if (mgmtEl) {
                    const activeEl = document.activeElement;
                    const isEditingMgmt = activeEl && mgmtEl.contains(activeEl);
                    if (!isEditingMgmt) {
                        mgmtEl.innerHTML = _renderProfileMgmtPanel(slotIdx, data);
                    }
                }
            }

            const defaultAv = getDefaultDiscordAvatar(data.id);
            const avExt = String(data.avatar || '').startsWith('a_') ? 'gif' : 'png';
            const rawAvatarUrl = data.avatar_url || (data.avatar ? `https://cdn.discordapp.com/avatars/${data.id}/${data.avatar}.${avExt}?size=128` : defaultAv);
            const avatarUrl = _escapeHtml(rawAvatarUrl);
            const displayName = _escapeHtml(data.global_name || data.display_name || data.username);
            const tag = _escapeHtml(data.discriminator && data.discriminator !== '0' ? `#${data.discriminator}` : `@${data.username}`);
            const safeId = _escapeHtml(data.id);

            const stKey = String(data.presence_status || 'online').toLowerCase();
            const stMeta = DISCORD_STATUS_META[stKey] || DISCORD_STATUS_META.online;
            const customText = data.custom_status && data.custom_status.text ? _escapeHtml(data.custom_status.text) : '';
            const customEmoji = data.custom_status && data.custom_status.emoji_name ? _escapeHtml(data.custom_status.emoji_name) + ' ' : '';
            const bioHtml = data.bio
                ? _escapeHtml(data.bio).replace(/\n/g, '<br>')
                : '<span style="color:rgba(255,255,255,0.35); font-style:italic;">No bio set</span>';

            let bannerHeader = '';
            const safeBanner = _safeHttpsUrl(data.banner_url);
            const safeAccent = _safeHexColor(data.accent_color_hex);
            if (safeBanner) {
                bannerHeader = `<div style="height:64px; border-radius:6px 6px 0 0; overflow:hidden; background:#111; border-bottom:1px solid rgba(255,255,255,0.08);"><img src="${_escapeHtml(safeBanner)}" alt="Profile Banner" style="width:100%; height:100%; object-fit:cover; display:block;" onerror="this.parentElement.remove()"></div>`;
            } else if (safeAccent) {
                bannerHeader = `<div style="height:18px; border-radius:6px 6px 0 0; background:${safeAccent}; opacity:0.85;"></div>`;
            }

            liveContainer.innerHTML = `
            <div style="background:rgba(255,255,255,0.04); border-radius:8px; border:1px solid rgba(255,255,255,0.1); overflow:hidden;">
                ${bannerHeader}
                <div style="padding:14px 16px;">
                    <div style="display:flex; align-items:center; gap:16px;">
                        <div style="position:relative; flex-shrink:0;">
                            <img src="${avatarUrl}" style="width:62px; height:62px; border-radius:50%; border:2px solid var(--c1); box-shadow:0 0 15px rgba(204,0,0,0.45); object-fit:cover; display:block;" onerror="this.onerror=null;this.src='${defaultAv}'">
                            <div style="position:absolute; bottom:2px; right:2px; width:14px; height:14px; background:${stMeta.color}; border-radius:50%; border:2px solid #0a0a0a; box-shadow:0 0 8px ${stMeta.color};" title="${_escapeHtml(stMeta.label)}"></div>
                        </div>
                        <div style="overflow:hidden; flex:1;">
                            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                                <div style="font-family:'Bebas Neue', sans-serif; font-size:22px; letter-spacing:1px; color:#fff; line-height:1.1; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${displayName}</div>
                                <span style="font-family:'Space Grotesk', sans-serif; font-size:10px; font-weight:700; letter-spacing:0.08em; text-transform:uppercase; padding:2px 7px; border-radius:3px; border:1px solid ${stMeta.color}; color:${stMeta.color};">${_escapeHtml(stMeta.label)}</span>
                            </div>
                            <div style="font-family:'Space Grotesk', sans-serif; font-size:12px; color:var(--c2); margin-top:2px;">${tag}</div>
                            ${customText ? `<div style="font-family:'Space Grotesk', sans-serif; font-size:11px; color:rgba(255,255,255,0.8); margin-top:3px;">${customEmoji}${customText}</div>` : ''}
                            <div style="font-family:'Space Grotesk', sans-serif; font-size:11px; color:rgba(255,255,255,0.4); margin-top:3px;">ID: <span style="font-family:monospace; color:rgba(255,255,255,0.7);">${safeId}</span></div>
                        </div>
                    </div>
                    <div style="margin-top:12px; padding-top:10px; border-top:1px solid rgba(255,255,255,0.08); font-family:'Space Grotesk', sans-serif;">
                        <div style="font-size:10px; letter-spacing:0.1em; text-transform:uppercase; color:rgba(255,255,255,0.45); margin-bottom:4px;">About Me</div>
                        <div style="font-size:12px; color:rgba(255,255,255,0.86); line-height:1.45; word-break:break-word;">${bioHtml}</div>
                    </div>
                </div>
            </div>`;
        } else {
            const errMsg = _escapeHtml(data.error || `HTTP ${r.status}`);
            const editHint = slotIdx !== null
                ? `<div style="margin-top:6px; font-size:11px; color:rgba(255,255,255,0.6);">Token rejected by Discord. Click <strong>Edit Account</strong> to paste a fresh active Discord user token.</div>`
                : '';
            liveContainer.innerHTML = `<div style="font-size:12px; color:#ff3333; font-family:'Space Grotesk', sans-serif; background:rgba(255,51,51,0.08); border:1px solid rgba(255,51,51,0.25); padding:10px 12px; border-radius:6px;">Invalid Discord Token (${errMsg})${editHint}</div>`;
        }
    } catch (e) {
        if (_profileReqSeq[containerId] !== seq) return;
        const liveContainer = document.getElementById(containerId);
        if (liveContainer) {
            const msg = (e && e.name === 'AbortError') ? 'Profile request timed out.' : _escapeHtml(e.message || e);
            liveContainer.innerHTML = `<div style="font-size:12px; color:#ff3333; font-family:'Space Grotesk', sans-serif;">Error loading profile: ${msg}</div>`;
        }
    }
}

async function _postDiscordProfileUpdate(slotIdx, payload, successMsg) {
    try {
        const res = await fetch('/api/discord/profile', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ slot: slotIdx, ...payload })
        });
        let data = {};
        try {
            data = await res.json();
        } catch (_) {}
        if (!res.ok || !data.ok) {
            showToast('ERROR', data.error || `Profile update failed (HTTP ${res.status}).`);
            return false;
        }
        showToast('UPDATED', successMsg);
        const tKey = slotIdx === 1 ? 'token' : 'token2';
        const cfgKey = slotIdx === 1 ? 'token_configured' : `token${slotIdx}_configured`;
        if (localConfig[tKey] || localConfig[cfgKey]) {
            fetchAndInjectProfileData(localConfig[tKey] || '', `prof-display-${slotIdx}`, slotIdx);
        }
        return true;
    } catch (e) {
        showToast('ERROR', e.message || String(e));
        return false;
    }
}

async function setAccountPresence(slotIdx, status) {
    playSound('click');
    await _postDiscordProfileUpdate(slotIdx, { status }, `Discord status set to ${status.toUpperCase()}.`);
}

async function saveAccountCustomStatus(slotIdx, clear = false) {
    playSound('click');
    const input = document.getElementById(`prof_custom_status_${slotIdx}`);
    const text = clear ? '' : (input ? input.value.trim() : '');
    if (clear && input) input.value = '';
    const snap = _profileSnapshotBySlot[slotIdx] || {};
    const payload = { custom_status: text };
    if (snap.presence_status) payload.status = snap.presence_status;
    if (!clear && snap.custom_status && snap.custom_status.emoji_name) {
        payload.custom_emoji = snap.custom_status.emoji_name;
    }
    await _postDiscordProfileUpdate(
        slotIdx,
        payload,
        clear ? 'Custom status cleared.' : 'Custom status updated.'
    );
}

async function saveAccountBio(slotIdx) {
    playSound('click');
    const input = document.getElementById(`prof_bio_${slotIdx}`);
    const bio = input ? input.value : '';
    await _postDiscordProfileUpdate(slotIdx, { bio }, 'Discord bio updated.');
}


function showEditAccountForm(idx, isNew = false) {
    playSound('click');
    const container = document.getElementById('profiles-container');
    const tKey = idx === 1 ? 'token' : 'token2';
    const cfgKey = idx === 1 ? 'token_configured' : `token${idx}_configured`;
    const cKey = idx === 1 ? 'pokemon_channel' : 'pokemon_channel2';
    
    const currentToken = isNew ? '' : normalizeTokenInput(localConfig[tKey] || '');
    const hasServerToken = !isNew && Boolean(localConfig[cfgKey]);
    const tokenPlaceholder = hasServerToken && !currentToken
        ? 'Token configured on server (paste new token to replace)'
        : 'Paste Discord user token here';
    const currentChannels = isNew ? '' : (localConfig[cKey] || '');

    const html = `
    <div class="card" style="grid-column: 1/-1;">
        <div class="card-num">${isNew ? 'NEW_' : 'EDIT_'}${idx}</div>
        <div class="card-icon">${idx === 1 ? '◈' : '◎'}</div>
        <h3 style="color:${idx === 1 ? 'var(--c1)' : 'var(--c2)'};">${isNew ? 'Add' : 'Edit'} Account ${idx}</h3>
        
        <div class="form-group">
            <label style="display:block; font-family:'Space Grotesk'; font-size:12px; margin-bottom:5px; color:rgba(255,255,255,0.7);">Discord User Token</label>
            <div style="display:flex; gap:10px;">
                <input type="text" id="edit_token_${idx}" value="${_escapeHtml(currentToken)}" placeholder="${tokenPlaceholder}" oninput="debouncedPreviewAccount(${idx})" style="flex:1;">
                <button type="button" class="btn btn-ghost-dark" style="white-space:nowrap;" onclick="previewEditAccountProfile(${idx})">Load Profile</button>
            </div>
        </div>

        <div id="edit_profile_preview_${idx}" style="margin-top:14px; min-height:44px;"></div>

        <div class="form-group" style="margin-top:20px;">
            <label style="display:block; font-family:'Space Grotesk'; font-size:12px; margin-bottom:5px; color:rgba(255,255,255,0.7);">Target Channels</label>
            <input type="text" id="edit_channels_${idx}" value="${_escapeHtml(currentChannels)}" placeholder="Selected Channel IDs (comma separated)">
            <button type="button" class="btn btn-ghost-dark" style="width:100%; margin-top:10px;" onclick="loadDiscordServersForEdit(${idx})">Fetch Servers & Channels</button>
            <div id="edit_servers_container_${idx}" style="margin-top:10px; max-height:250px; overflow-y:auto; border:1px solid rgba(255,255,255,0.1); padding:10px; border-radius:4px; display:none; flex-direction:column; gap:10px;"></div>
        </div>

        <div style="display:flex; gap:15px; margin-top:25px;">
            <button type="button" class="btn" style="flex:1;" onclick="saveAccountForm(${idx}, ${Boolean(isNew)})">Save &amp; Sync Account</button>
            <button type="button" class="btn btn-ghost-dark" style="flex:1;" onclick="renderDynamicProfiles(true)">Cancel</button>
        </div>
    </div>`;

    container.innerHTML = html;
    syncAccessModeUI();
    if ((currentToken && currentToken.trim()) || hasServerToken) {
        fetchAndInjectProfileData(currentToken.trim(), `edit_profile_preview_${idx}`, idx);
    }
}

let _profilePreviewTimer = null;
function debouncedPreviewAccount(idx) {
    clearTimeout(_profilePreviewTimer);
    _profilePreviewTimer = setTimeout(() => previewEditAccountProfile(idx), 450);
}

function previewEditAccountProfile(idx) {
    const tokenInput = document.getElementById(`edit_token_${idx}`);
    const val = normalizeTokenInput(tokenInput ? tokenInput.value : '');
    if (tokenInput && tokenInput.value !== val) {
        tokenInput.value = val;
    }
    fetchAndInjectProfileData(val, `edit_profile_preview_${idx}`, idx);
}

function loadDiscordServersForEdit(idx) {
    const tokenInput = document.getElementById(`edit_token_${idx}`);
    const val = normalizeTokenInput(tokenInput ? tokenInput.value : '');
    const cfgKey = idx === 1 ? 'token_configured' : `token${idx}_configured`;
    const hasServerToken = Boolean(localConfig && localConfig[cfgKey]);
    if (tokenInput && tokenInput.value !== val) {
        tokenInput.value = val;
    }
    if (!val && !hasServerToken) {
        showToast('ERROR', 'Please enter a token first.');
        return;
    }
    loadDiscordServers(`edit_channels_${idx}`, `edit_servers_container_${idx}`, val, idx);
}

async function saveAccountForm(idx, isNew = false) {
    playSound('click');
    const tKey = idx === 1 ? 'token' : 'token2';
    const cfgKey = idx === 1 ? 'token_configured' : `token${idx}_configured`;
    const cKey = idx === 1 ? 'pokemon_channel' : 'pokemon_channel2';
    const sKey = idx === 1 ? 'token_status' : 'token_status2';

    const tokenInput = document.getElementById(`edit_token_${idx}`);
    const tokenVal = normalizeTokenInput(tokenInput ? tokenInput.value : '');
    if (tokenInput) tokenInput.value = tokenVal;
    const channelsVal = document.getElementById(`edit_channels_${idx}`).value.trim();
    const keepExistingToken = !tokenVal && !isNew && Boolean(localConfig[cfgKey]);

    if (!tokenVal && !keepExistingToken) {
        showToast('ERROR', 'Token cannot be empty.');
        return;
    }
    
    const otherTKey = idx === 1 ? 'token2' : 'token';
    if (tokenVal && normalizeTokenInput(localConfig[otherTKey] || '') === tokenVal) {
        showToast('ERROR', 'This token is already added to another account.');
        return;
    }

    const nextStatus = localConfig[sKey] || 'enabled';
    const patch = { [cKey]: channelsVal, [sKey]: nextStatus };
    if (tokenVal) patch[tKey] = tokenVal;
    const ok = await pushConfig(patch);
    if (!ok) {
        showToast('ERROR', 'Failed to save account configuration.');
        return;
    }
    delete _profileSnapshotBySlot[idx];
    if (tokenVal) {
        localConfig[tKey] = tokenVal;
        localConfig[cfgKey] = true;
    }
    localConfig[cKey] = channelsVal;
    localConfig[sKey] = nextStatus;
    showToast('SAVED', `Account ${idx} synced to config & engine.`);
    
    // Clear edit form and return to cards view
    _lastRenderedProfilesKey = '';
    const container = document.getElementById('profiles-container');
    if (container) container.innerHTML = '';
    renderDynamicProfiles(true);
}

async function toggleAccountStatus(idx) {
    const sKey = idx === 1 ? 'token_status' : 'token_status2';
    const current = localConfig[sKey] || 'enabled';
    const nextVal = current === 'enabled' ? 'disabled' : 'enabled';
    
    playSound(nextVal === 'enabled' ? 'toggle-on' : 'toggle-off');
    const ok = await pushConfig({ [sKey]: nextVal });
    if (!ok) {
        showToast('ERROR', 'Failed to update engine status.');
        return;
    }
    localConfig[sKey] = nextVal;
    renderDynamicProfiles();
}

async function deleteAccount(idx) {
    if (confirm(`Are you sure you want to delete Account ${idx}?`)) {
        playSound('fail');
        const tKey = idx === 1 ? 'token' : 'token2';
        const cKey = idx === 1 ? 'pokemon_channel' : 'pokemon_channel2';
        const aKey = idx === 1 ? 'afk_msg1' : 'afk_msg2';
        const sKey = idx === 1 ? 'token_status' : 'token_status2';

        const ok = await pushConfig({ [tKey]: '', [cKey]: '', [aKey]: '', [sKey]: '' });
        if (!ok) {
            showToast('ERROR', 'Failed to delete account.');
            return;
        }
        delete _profileSnapshotBySlot[idx];
        const cfgKey = idx === 1 ? 'token_configured' : `token${idx}_configured`;
        localConfig[tKey] = '';
        localConfig[cfgKey] = false;
        localConfig[cKey] = '';
        localConfig[aKey] = '';
        localConfig[sKey] = '';
        _lastRenderedProfilesKey = '';
        showToast('DELETED', `Account ${idx} removed.`);
        setTimeout(() => renderDynamicProfiles(true), 100);
    }
}


/* ══ UI LOGIC PORTED FROM ref.html ══ */

const BG_IMAGES = [
    'https://images.unsplash.com/photo-1518709268805-4e9042af9f23?w=1600',
    'https://images.unsplash.com/photo-1579547944212-c4f4961a8dd8?w=1600',
    'https://images.unsplash.com/photo-1558618666-fcd25c85cd64?w=1600',
    'https://images.unsplash.com/photo-1506905925346-21bda4d32df4?w=1600',
    'https://images.unsplash.com/photo-1531366936337-7c912a4589a7?w=1600'
];

const WM_FONTS = [
    "'Bebas Neue',sans-serif",
    "'Orbitron',sans-serif",
    "'Playfair Display',serif"
];
const WM_SIZES = ['12vw', '14vw', '18vw', '22vw', '10vw'];

// Pokemon Theme Colors: C1 (Crimson), C2 (Yellow)
const COLORS = [
    ['#CC0000', '#FFCC00'],
    ['#ff2d55', '#0affe4'],
    ['#ff6b35', '#c7ff3a']
];

const SEED = Math.floor(Math.random() * BG_IMAGES.length);
let bgIdx = SEED;
let colorIdx = Math.floor(Math.random() * COLORS.length);

function applyColors(i) {
    const [c1, c2] = COLORS[i % COLORS.length];
    document.documentElement.style.setProperty('--c1', c1);
    document.documentElement.style.setProperty('--c2', c2);
    const colorBleed = document.getElementById('colorBleed');
    if(colorBleed) {
        colorBleed.style.background = `radial-gradient(ellipse at 30% 70%, ${c1}44, transparent 60%), radial-gradient(ellipse at 70% 30%, ${c2}33, transparent 60%)`;
    }
}

function setWatermark() {
    const wm = document.getElementById('wm');
    if(!wm) return;
    const fi = Math.floor(Math.random() * WM_FONTS.length);
    const si = Math.floor(Math.random() * WM_SIZES.length);
    wm.style.fontFamily = WM_FONTS[fi];
    wm.style.fontSize = WM_SIZES[si];
}

function loadBg(idx) {
    const bgImg = document.getElementById('bg-img');
    if(!bgImg) return;
    const url = BG_IMAGES[idx % BG_IMAGES.length];
    const tmp = new Image();
    tmp.onload = () => {
        bgImg.classList.remove('fade-in');
        bgImg.classList.add('fade-out');
        setTimeout(() => {
            bgImg.src = url;
            bgImg.classList.remove('fade-out');
            bgImg.classList.add('fade-in');
        }, 600);
    };
    tmp.src = url;
}

// Global initialization
window.addEventListener('load', () => {
    
    // Wait for DOM to be fully populated by other scripts (like navigationbar.js)
    setTimeout(() => {
        // UI Init
        setWatermark();
        applyColors(0); // force pokemon colors first
        loadBg(bgIdx);
        
        setInterval(() => {
            bgIdx++; colorIdx++;
            applyColors(colorIdx);
            loadBg(bgIdx);
        }, 12000);
        setInterval(setWatermark, 8000);
        
        // Remove Loader
        const loader = document.getElementById('loader');
        if (loader) {
            setTimeout(() => {
                loader.classList.add('done');
            }, 1800);
        }

        // Custom Cursor Disabled — Standard Mouse Cursor Restored


        // Scroll Logic for Nav & Dots
        window.addEventListener('scroll', () => {
            const nav = document.getElementById('navbar');
            if(nav) nav.classList.toggle('scrolled', window.scrollY > 60);
            
            const pctEl = document.getElementById('scrollPct');
            if(pctEl) {
                const h = document.body.scrollHeight - window.innerHeight;
                const pct = Math.round(window.scrollY / Math.max(1, h) * 100);
                pctEl.textContent = String(pct).padStart(2, '0');
            }

            const dots = document.querySelectorAll('.slide-dot');
            if(dots.length > 0) {
                const sections = ['hero', 'work', 'services', 'contact'];
                sections.forEach((id, i) => {
                    const el = document.getElementById(id);
                    if (!el) return;
                    const r = el.getBoundingClientRect();
                    if(dots[i]) dots[i].classList.toggle('active', r.top <= window.innerHeight / 2 && r.bottom > window.innerHeight / 2);
                });
            }
        });

        // Marquee
        const mq = document.getElementById('mq');
        if (mq) {
            const MQ_ITEMS = ['PROJECT STORMGOD', 'v4.0.0', 'RAYZIEN', 'AUTOCATCHER', '◈', 'SYSTEM SECURE', 'LIFETIME', '◈'];
            const fill = [...MQ_ITEMS, ...MQ_ITEMS, ...MQ_ITEMS, ...MQ_ITEMS];
            fill.forEach(txt => {
                const d = document.createElement('div');
                d.className = 'marquee-item';
                d.innerHTML = `<span class="dot"></span>${txt}`;
                mq.appendChild(d);
            });
        }

        // Frame by Frame Animation
        const frames = document.querySelectorAll('.fbf-frame');
        const fbfCtr = document.getElementById('fbfCounter');
        if(frames.length > 0 && fbfCtr) {
            let fi = 0;
            const FBF_FPS = 8;
            setInterval(() => {
                frames[fi].classList.remove('visible');
                fi = (fi + 1) % frames.length;
                frames[fi].classList.add('visible');
                fbfCtr.textContent = String(fi + 1).padStart(2, '0') + ' / ' + String(frames.length).padStart(2, '0');
            }, 1000 / FBF_FPS);
        }

        // Scroll Intersection Observer
        const obs = new IntersectionObserver(entries => {
            entries.forEach(e => {
                if (e.isIntersecting) {
                    e.target.style.animation = 'fadeSlideUp .7s ease both';
                    obs.unobserve(e.target);
                }
            });
        }, { threshold: .15 });
        document.querySelectorAll('.card,.section-h2,.section-label').forEach(el => obs.observe(el));

    }, 200); // slight delay to allow document structure to build

    try {
        const saved = localStorage.getItem('structuredCatches');
        if (saved) {
            structuredCatches = JSON.parse(saved);
            renderCatchesGallery();
            updateAcquisitionsMetrics();
        }
    } catch (e) {}

    connectWebSocket();
    if (document.getElementById('home-suser-scope-mode')) loadHomeSearchGuilds(false, true);
    setTimeout(refreshNavAccountWidget, 250);

    // Attach dynamic form listeners if present
    document.querySelectorAll('input[type="text"], input[type="password"], input[type="url"], input[type="number"], select, textarea').forEach(input => {
        input.addEventListener('change', () => {
            const id = input.id;
            if (id && !id.startsWith('react') && !id.startsWith('awake_') && id !== 'settings-search-input' && id !== 'searchPokemon' && !id.startsWith('edit_') && !input.closest('#profiles-container') && !input.closest('#afk-hero-box') && !input.closest('#home-suser-section')) {
                if (id === 'stt_api_key' && !input.value.trim()) return;
                localConfig[id] = input.value;
                pushConfig({ [id]: input.value });
            }
        });
    });

    const searchInput = document.getElementById('searchPokemon');
    if (searchInput) searchInput.addEventListener('input', renderCatchesGallery);
    const filterSelect = document.getElementById('filterPokemon');
    if (filterSelect) filterSelect.addEventListener('change', renderCatchesGallery);
});

// ── SETTINGS SEARCH, PER-COG TOGGLES & OSINT CATEGORY ────────────────────────
const _COG_CATEGORIES = {
    core: ['extract', 'saved', 'likes', 'suser'],
    modular: ['c-text-tools', 'c-lookups', 'c-presence', 'c-profile-tools', 'c-macros', 'c-chat-utils', 'c-recon', 'c-productivity'],
    osint: ['c-osint-discord', 'c-osint-network', 'c-osint-identity', 'c-osint-media'],
};

function filterSettingsModules() {
    const inp = document.getElementById('settings-search-input');
    const stat = document.getElementById('settings-search-status');
    const q = String((inp && inp.value) || '').trim().toLowerCase();
    const cards = document.querySelectorAll('.sg-setting-card');
    let visibleCards = 0;
    cards.forEach(card => {
        const cardHay = String(card.dataset.search || card.textContent || '').toLowerCase();
        const rows = card.querySelectorAll('.sg-search-row');
        if (!q) {
            card.style.display = '';
            rows.forEach(r => { r.style.display = 'flex'; if (r.classList.contains('form-group')) r.style.display = 'block'; });
            visibleCards++;
            return;
        }
        let rowHits = 0;
        rows.forEach(r => {
            const rh = String(r.dataset.search || r.textContent || '').toLowerCase();
            if (rh.includes(q)) rowHits++;
        });
        rows.forEach(r => {
            const rh = String(r.dataset.search || r.textContent || '').toLowerCase();
            const show = rowHits > 0 ? rh.includes(q) : cardHay.includes(q);
            r.style.display = show ? (r.classList.contains('row-switch') ? 'flex' : 'block') : 'none';
        });
        const cardMatch = cardHay.includes(q) || rowHits > 0;
        card.style.display = cardMatch ? '' : 'none';
        if (cardMatch) visibleCards++;
    });
    if (stat) {
        stat.textContent = q
            ? `Filtered by "${q}": showing ${visibleCards} / ${cards.length} settings card(s)`
            : `Showing all ${cards.length} settings sections and cog toggles`;
    }
}

function clearSettingsSearch() {
    const inp = document.getElementById('settings-search-input');
    if (inp) {
        inp.value = '';
        filterSettingsModules();
        inp.focus();
    }
}

async function toggleSettingBool(cfgKey, switchId, defaultOn = true) {
    const sw = document.getElementById(switchId);
    const curRaw = localConfig ? localConfig[cfgKey] : undefined;
    const isCurrentlyOn = curRaw === undefined || curRaw === '' ? Boolean(defaultOn) : String(curRaw).toLowerCase() !== 'false';
    const nextVal = isCurrentlyOn ? 'false' : 'true';
    localConfig[cfgKey] = nextVal;
    if (sw) sw.className = 'toggle-switch' + (nextVal === 'true' ? ' active' : '');
    playSound(nextVal === 'true' ? 'toggle-on' : 'toggle-off');
    const ok = await pushConfig({ [cfgKey]: nextVal });
    showToast(ok ? 'SETTINGS' : 'ERROR', ok ? `Updated ${cfgKey} = ${nextVal}.` : `Failed to update ${cfgKey}.`);
}

function _ensureCogToggleRow(cog) {
    const cname = String((cog && cog.name) || '').trim().toLowerCase();
    if (!cname || document.getElementById(`cogSwitch-${cname}`)) return;
    const isOsint = cname.startsWith('c-osint-');
    const host = document.getElementById(isOsint ? 'settings-osint-card' : 'settings-cogs-grid');
    if (!host) return;
    const cmds = Array.isArray(cog.commands) && cog.commands.length
        ? ` (${cog.commands.map(c => '.' + c).slice(0, 4).join(', ')})`
        : '';
    const desc = String(cog.description || (cog.status === 'DISABLED' ? 'Disabled in config' : 'Plug-and-play cog')).trim();
    const row = document.createElement('div');
    row.className = 'row-switch sg-cog-row sg-search-row';
    row.dataset.cog = cname;
    row.dataset.search = `${cname} ${desc} ${(cog.commands || []).join(' ')}`.toLowerCase();
    row.style.cssText = 'display:flex; justify-content:space-between; align-items:center;';
    const activeCls = cog.status === 'LOADED' ? ' active' : '';
    const safeName = _escapeHtml(cname);
    row.innerHTML = `
        <div>
            <span style="display:block; font-family:'Space Grotesk'; font-size:13px; font-weight:700;">${safeName}${_escapeHtml(cmds)}</span>
            <span style="font-family:'Space Grotesk'; font-size:11px; color:rgba(255,255,255,0.45);">${_escapeHtml(desc)}</span>
        </div>
        <div class="toggle-switch${activeCls}" id="cogSwitch-${safeName}" onclick="toggleSingleCog('${safeName}')"></div>`;
    host.appendChild(row);
}

function _applyCogsSummaryToSettings(data) {
    const cogs = Array.isArray(data && data.cogs) ? data.cogs : [];
    const statusMap = {};
    cogs.forEach(c => {
        const cname = String(c.name || '').toLowerCase();
        statusMap[cname] = String(c.status || '').toUpperCase();
        _ensureCogToggleRow(c);
        const sw = document.getElementById(`cogSwitch-${cname}`);
        if (sw) {
            sw.className = 'toggle-switch' + (c.status === 'LOADED' ? ' active' : '');
        }
    });
    Object.entries(_COG_CATEGORIES).forEach(([cat, names]) => {
        const catSw = document.getElementById(`catSwitch-${cat}`);
        if (!catSw) return;
        const known = names.filter(n => n in statusMap);
        if (!known.length) return;
        const anyOn = known.some(n => statusMap[n] === 'LOADED');
        catSw.className = 'toggle-switch' + (anyOn ? ' active' : '');
    });
}

async function loadSettingsCogs() {
    try {
        const r = await fetch('/api/cogs');
        if (!r.ok) return;
        const d = await r.json();
        _applyCogsSummaryToSettings(d);
    } catch (_) {}
}

async function toggleSingleCog(cogName) {
    const sw = document.getElementById(`cogSwitch-${cogName}`);
    const currentlyActive = sw ? sw.classList.contains('active') : true;
    const action = currentlyActive ? 'disable' : 'enable';
    playSound(action === 'enable' ? 'toggle-on' : 'toggle-off');
    try {
        const r = await fetch('/api/cogs', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action, name: cogName }),
        });
        const d = await r.json();
        if (d && d.summary) _applyCogsSummaryToSettings(d.summary);
        loadCogsSummary();
        showToast(d.ok ? 'COG MODULE' : 'COG NOTICE', d.message || d.error || `${cogName} ${action}d.`);
    } catch (e) {
        showToast('ERROR', String(e));
    }
}

async function toggleCogCategory(categoryName) {
    const catSw = document.getElementById(`catSwitch-${categoryName}`);
    const currentlyActive = catSw ? catSw.classList.contains('active') : true;
    const action = currentlyActive ? 'disable_category' : 'enable_category';
    const names = _COG_CATEGORIES[categoryName] || [];
    playSound(action === 'enable_category' ? 'toggle-on' : 'toggle-off');
    try {
        const r = await fetch('/api/cogs', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action, category: categoryName, names }),
        });
        const d = await r.json();
        if (d && d.summary) _applyCogsSummaryToSettings(d.summary);
        loadCogsSummary();
        showToast(d.ok ? 'COG CATEGORY' : 'COG NOTICE', d.message || d.error || `${categoryName} updated.`);
    } catch (e) {
        showToast('ERROR', String(e));
    }
}

// ── SAVE PROFILE & TRACK PROFILE VAULT ─────────────────────────────────────
const _cachedUserProfiles = {};
const _profileVaultSaved = new Set();
const _profileVaultTracked = new Set();

async function loadProfileVault() {
    try {
        const r = await fetch('/api/profiles/vault');
        if (!r.ok) return;
        const d = await r.json();
        if (!d || !d.ok) return;
        _profileVaultSaved.clear();
        _profileVaultTracked.clear();
        (d.saved || []).forEach(p => _profileVaultSaved.add(String(p.user_id || '')));
        (d.tracked || []).forEach(p => { if (Number(p.enabled) === 1) _profileVaultTracked.add(String(p.user_id || '')); });
        renderProfilesVaultUI(d);
    } catch (_) {}
}

function renderProfilesVaultUI(vault) {
    const box = document.getElementById('profiles-vault-container');
    if (!box) return;
    const saved = Array.isArray(vault && vault.saved) ? vault.saved : [];
    const tracked = Array.isArray(vault && vault.tracked) ? vault.tracked : [];
    const changes = Array.isArray(vault && vault.changes) ? vault.changes : [];

    const savedHtml = saved.length ? saved.map(p => {
        const uid = _escapeHtml(p.user_id);
        const av = _safeHttpsUrl(p.avatar_url) || getDefaultDiscordAvatar(p.user_id);
        const title = _escapeHtml(p.global_name || p.username || uid);
        const handle = _escapeHtml(p.username ? `@${p.username}` : uid);
        const isTracked = _profileVaultTracked.has(String(p.user_id || ''));
        return `
            <div style="display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; padding:12px; background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.1); border-left:2px solid var(--c2);">
                <div style="display:flex; align-items:center; gap:12px; min-width:0;">
                    <img src="${_escapeHtml(av)}" alt="${title}" style="width:42px; height:42px; border-radius:50%; object-fit:cover; border:1px solid var(--c2);">
                    <div>
                        <div style="font-family:'Space Grotesk',sans-serif; font-weight:700; color:#fff; font-size:14px;">${title} <span style="color:var(--c2); font-size:12px;">${handle}</span></div>
                        <div style="font-family:monospace; font-size:11px; color:rgba(255,255,255,0.5);">ID: ${uid} · Saved: ${_escapeHtml(p.saved_at || '')}</div>
                    </div>
                </div>
                <div style="display:flex; gap:8px; flex-wrap:wrap;">
                    <button type="button" class="btn btn-ghost-dark" style="padding:5px 10px; font-size:11px; ${isTracked ? 'border-color:#00e676; color:#00e676;' : ''}" onclick="toggleTrackProfileAction('${uid}', this)">${isTracked ? 'TRACKING: ON' : 'TRACK PROFILE'}</button>
                    <button type="button" class="btn btn-danger" style="padding:5px 10px; font-size:11px;" onclick="unsaveUserProfileAction('${uid}')">UNSAVE</button>
                </div>
            </div>`;
    }).join('') : '<div style="font-size:12px; color:rgba(255,255,255,0.45);">No saved profiles yet. Search a user on Home and click SAVE PROFILE.</div>';

    const changesHtml = changes.length ? changes.slice(0, 15).map(ch => `
        <div style="font-family:monospace; font-size:11px; padding:6px 10px; background:rgba(255,255,255,0.02); border-left:2px solid var(--c1); color:rgba(255,255,255,0.78);">
            [${_escapeHtml(ch.detected_at || '')}] UID ${_escapeHtml(ch.user_id)} · <strong>${_escapeHtml(ch.field)}</strong>: ${_escapeHtml(ch.old_val || '')} -&gt; ${_escapeHtml(ch.new_val || '')}
        </div>`).join('') : '<div style="font-size:12px; color:rgba(255,255,255,0.42);">No tracked profile changes recorded yet.</div>';

    box.innerHTML = `
        <div style="font-family:'Space Grotesk',sans-serif; font-size:11px; font-weight:700; letter-spacing:0.12em; color:var(--c2); text-transform:uppercase;">Saved Profiles (${saved.length}) · Active Tracked (${tracked.filter(t => Number(t.enabled) === 1).length})</div>
        <div style="display:flex; flex-direction:column; gap:8px;">${savedHtml}</div>
        <div style="font-family:'Space Grotesk',sans-serif; font-size:11px; font-weight:700; letter-spacing:0.12em; color:var(--c1); text-transform:uppercase; margin-top:10px;">Detected Profile Changes Log</div>
        <div style="display:flex; flex-direction:column; gap:5px;">${changesHtml}</div>`;
}

async function saveUserProfileAction(uid, btn = null) {
    const cleanUid = String(uid || '').trim();
    if (!cleanUid) return;
    const snap = _cachedUserProfiles[cleanUid] || {};
    const payload = {
        action: 'save',
        user_id: cleanUid,
        username: snap.username || '',
        global_name: snap.global_name || '',
        avatar_url: snap.avatar_url || getDefaultDiscordAvatar(cleanUid),
        banner_url: snap.banner_url || '',
        bio: snap.bio || '',
        mutual_guilds: snap.mutual_guilds || snap.servers || [],
    };
    try {
        const r = await fetch('/api/profiles/save', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const d = await r.json();
        if (d && d.ok) {
            _profileVaultSaved.add(cleanUid);
            if (btn) btn.textContent = 'SAVED PROFILE';
            showToast('PROFILE SAVED', `Saved profile ${snap.global_name || snap.username || cleanUid} to vault.`);
            loadProfileVault();
        } else {
            showToast('ERROR', (d && d.error) || 'Could not save profile.');
        }
    } catch (e) {
        showToast('ERROR', String(e));
    }
}

async function unsaveUserProfileAction(uid) {
    try {
        const r = await fetch('/api/profiles/save', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'delete', user_id: String(uid || '').trim() }),
        });
        const d = await r.json();
        if (d && d.ok) {
            _profileVaultSaved.delete(String(uid));
            showToast('PROFILE REMOVED', `Removed ${uid} from saved vault.`);
            loadProfileVault();
        }
    } catch (e) {
        showToast('ERROR', String(e));
    }
}

async function toggleTrackProfileAction(uid, btn = null) {
    const cleanUid = String(uid || '').trim();
    if (!cleanUid) return;
    const nextTrack = !_profileVaultTracked.has(cleanUid);
    const snap = _cachedUserProfiles[cleanUid] || {};
    try {
        const r = await fetch('/api/profiles/track', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                user_id: cleanUid,
                track: nextTrack,
                username: snap.username || '',
                global_name: snap.global_name || '',
                avatar_url: snap.avatar_url || '',
            }),
        });
        const d = await r.json();
        if (d && d.ok) {
            if (d.tracking) {
                _profileVaultTracked.add(cleanUid);
                if (btn) {
                    btn.textContent = 'TRACKING: ON';
                    btn.style.borderColor = '#00e676';
                    btn.style.color = '#00e676';
                }
            } else {
                _profileVaultTracked.delete(cleanUid);
                if (btn) {
                    btn.textContent = 'TRACK PROFILE';
                    btn.style.borderColor = '';
                    btn.style.color = '';
                }
            }
            showToast('PROFILE TRACKER', `${d.tracking ? 'Started' : 'Stopped'} tracking profile ${cleanUid}.`);
            loadProfileVault();
        } else {
            showToast('ERROR', (d && d.error) || 'Could not update tracking.');
        }
    } catch (e) {
        showToast('ERROR', String(e));
    }
}

function bindCursorListeners() {
    const cur = document.getElementById('cursor');
    const ring = document.getElementById('cursor-ring');
    if (!cur || !ring) return;
    document.querySelectorAll('a,button,.card,input,select,.ham').forEach(el => {
        el.removeEventListener('mouseenter', _cursorEnter);
        el.removeEventListener('mouseleave', _cursorLeave);
        el.addEventListener('mouseenter', _cursorEnter);
        el.addEventListener('mouseleave', _cursorLeave);
    });
}
function _cursorEnter() {
    const cur = document.getElementById('cursor');
    const ring = document.getElementById('cursor-ring');
    if(cur) cur.style.transform = 'scale(3)'; 
    if(ring) ring.style.borderColor = 'var(--c1)';
}
function _cursorLeave() {
    const cur = document.getElementById('cursor');
    const ring = document.getElementById('cursor-ring');
    if(cur) cur.style.transform = 'scale(1)'; 
    if(ring) ring.style.borderColor = 'rgba(255,255,255,0.5)';
}

async function requestNotif() {
    if (!('Notification' in window)) {
        showToast('SYSTEM', 'Notifications not supported in this browser.');
        return;
    }
    if (Notification.permission === 'granted') {
        notificationsEnabled = true;
        showToast('SYSTEM', 'Notifications already enabled.');
        return;
    }
    const perm = await Notification.requestPermission();
    if (perm === 'granted') {
        notificationsEnabled = true;
        showToast('SYSTEM', 'Notifications enabled.');
    } else {
        showToast('SYSTEM', 'Please enable notifications in settings.');
    }
}

// Make toggleMenu global since it is used in HTML onclick
window.toggleMenu = function() {
    const ham = document.getElementById('ham');
    const menuOverlay = document.getElementById('menu-overlay');
    if (!ham || !menuOverlay) return;
    
    const isOpen = ham.classList.contains('open');
    ham.classList.toggle('open', !isOpen);
    menuOverlay.classList.toggle('open', !isOpen);
    document.body.style.overflow = !isOpen ? 'hidden' : '';
}
window.closeMenu = function() {
    const ham = document.getElementById('ham');
    if(ham && ham.classList.contains('open')) {
        window.toggleMenu();
    }
}
