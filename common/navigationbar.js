/**
 * PROJECT STORMGOD v4.0.0
 * Developed by rayzien
 * Pokémon 3-Color Theme Header Navigation Component
 */

function renderNavigationBar() {
    const placeholder = document.getElementById('header-placeholder');
    if (!placeholder) return;

    placeholder.innerHTML = `
        <nav id="navbar">
            <a href="/pages/index.html" class="logo">PROJECT STORMGOD</a>
            <ul class="nav-links">
                <li><a href="/pages/index.html" data-symbol="◈">Home</a></li>
                <li><a href="/pages/history.html" data-symbol="◉">Saved</a></li>
                <li><a href="/pages/settings.html" data-symbol="◫">Settings</a></li>
                <li><a href="/pages/profiles.html" data-symbol="◇">Profiles</a></li>
            </ul>
            <div class="nav-right">
                <div class="nav-account-wrap" id="nav-account-wrap">
                    <button type="button" class="notif-btn nav-pfp-btn" id="nav-account-btn" onclick="toggleNavAccountMenu(event)" title="Active Discord Account" aria-haspopup="true" aria-expanded="false">
                        <img id="nav-account-pfp" src="/assets/app_icon.png" alt="Account Avatar" onerror="this.onerror=null;this.src='/assets/app_icon.png';">
                        <span class="notif-dot" id="nav-account-dot"></span>
                        <span class="nav-multi-badge" id="nav-multi-badge" style="display:none;">2 ▾</span>
                    </button>
                    <div id="nav-account-dropdown" class="nav-account-dropdown" role="menu" aria-label="Accounts" style="display:none;">
                        <div class="nav-acc-header">
                            <span id="nav-acc-header-title">ACCOUNTS</span>
                            <a href="/pages/profiles.html" class="nav-acc-manage-link">PROFILES →</a>
                        </div>
                        <div id="nav-account-list" class="nav-acc-list">
                            <div style="padding:12px; font-size:11px; color:rgba(255,255,255,0.5);">Loading account...</div>
                        </div>
                        <div class="nav-acc-footer">
                            <button type="button" class="btn btn-ghost-dark" style="padding:5px 10px; font-size:10px; width:100%;" onclick="if(typeof requestNotif==='function') requestNotif(); closeNavAccountMenu();">DESKTOP ALERTS</button>
                        </div>
                    </div>
                </div>
                <button class="ham" id="ham" onclick="toggleMenu()">
                    <span></span><span></span><span></span>
                </button>
            </div>
        </nav>
    `;
}

document.addEventListener('DOMContentLoaded', renderNavigationBar);
