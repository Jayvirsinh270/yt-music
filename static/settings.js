/**
 * settings.js — Unified Settings, Integrations (Last.fm, Discord RPC),
 * Performance Mode, Stream Cache, Keyboard Cheat-Sheet & Screen Reader Track Announcer
 */

window.LinusSettings = (() => {
  const dialog = document.getElementById('settings-dialog');
  const closeBtn = document.getElementById('settings-close-btn');
  const tabBtns = document.querySelectorAll('.settings-tab-btn');
  const panels = document.querySelectorAll('.settings-panel');

  // Last.fm elements
  const lfmPill = document.getElementById('lastfm-status-pill');
  const lfmStatusText = document.getElementById('lastfm-status-text');
  const lfmDesc = document.getElementById('lastfm-desc');
  const lfmAuthBtn = document.getElementById('lastfm-authorize-btn');
  const lfmDisconnectBtn = document.getElementById('lastfm-disconnect-btn');
  const lfmTokenRow = document.getElementById('lastfm-token-row');
  const lfmTokenInput = document.getElementById('lastfm-token-input');
  const lfmTokenSubmitBtn = document.getElementById('lastfm-token-submit-btn');
  const lfmFeedback = document.getElementById('lastfm-feedback');

  // Discord RPC elements
  const discordPill = document.getElementById('discord-status-pill');
  const discordStatusText = document.getElementById('discord-status-text');
  const discordToggleBtn = document.getElementById('discord-toggle-btn');

  // Cache & Perf elements
  const cacheStatsText = document.getElementById('cache-stats-text');
  const cacheFeedback = document.getElementById('cache-feedback');
  const clearCacheBtn = document.getElementById('settings-clear-cache-btn');
  const perfBtns = document.querySelectorAll('[data-perf-mode]');

  function setFeedback(el, msg, kind = '') {
    if (!el) return;
    el.textContent = msg || '';
    el.className = `settings-feedback${kind ? ' ' + kind : ''}`;
  }

  function setActiveTab(tabName) {
    tabBtns.forEach((btn) => {
      const active = btn.dataset.settingsTab === tabName;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    panels.forEach((panel) => {
      panel.classList.toggle('hidden', panel.dataset.settingsPanel !== tabName);
    });
    if (tabName === 'system') refreshCacheInfo();
    if (tabName === 'integrations') {
      refreshLastFM();
      refreshDiscord();
    }
  }

  function syncPerfButtons() {
    let pref = 'auto';
    try {
      pref = localStorage.getItem('linus_perf_mode') || 'auto';
    } catch (_) {}
    perfBtns.forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.perfMode === pref);
    });
  }

  async function refreshLastFM() {
    if (!lfmPill || !lfmStatusText) return;
    try {
      const st = await (window.LinusLastFM?.fetchStatus?.() ?? fetch('/api/lastfm/status').then((r) => r.json()));
      if (st?.connected) {
        lfmPill.className = 'settings-status-pill connected';
        lfmStatusText.textContent = st.username ? `@${st.username}` : 'Connected';
        if (lfmDesc) lfmDesc.textContent = `Scrobbling active for ${st.username || 'your Last.fm account'}.`;
        lfmAuthBtn?.classList.add('hidden');
        lfmDisconnectBtn?.classList.remove('hidden');
        lfmTokenRow?.classList.add('hidden');
      } else if (st && st.configured === false) {
        lfmPill.className = 'settings-status-pill warn';
        lfmStatusText.textContent = 'Needs API Keys';
        if (lfmDesc) lfmDesc.textContent = 'Set LASTFM_API_KEY and LASTFM_API_SECRET in .env to enable scrobbling.';
        lfmAuthBtn?.classList.remove('hidden');
        lfmDisconnectBtn?.classList.add('hidden');
      } else {
        lfmPill.className = 'settings-status-pill';
        lfmStatusText.textContent = 'Not connected';
        if (lfmDesc) lfmDesc.textContent = 'Automatically scrobble tracks and update Now Playing on Last.fm.';
        lfmAuthBtn?.classList.remove('hidden');
        lfmDisconnectBtn?.classList.add('hidden');
      }
    } catch (_) {
      lfmPill.className = 'settings-status-pill';
      lfmStatusText.textContent = 'Unavailable';
    }
  }

  async function handleLastFMAuthorize() {
    setFeedback(lfmFeedback, '');
    try {
      const resp = await fetch('/api/lastfm/auth-url', { credentials: 'same-origin' });
      const data = await resp.json();
      if (!resp.ok || data.error) {
        setFeedback(lfmFeedback, data.error || 'Could not start Last.fm authorization.', 'err');
        return;
      }
      window.open(data.auth_url, '_blank', 'noopener,noreferrer');
      lfmTokenRow?.classList.remove('hidden');
      setFeedback(lfmFeedback, 'Authorize Linus in the new tab, then paste the token parameter below.');
      lfmTokenInput?.focus();
    } catch (_) {
      setFeedback(lfmFeedback, 'Network error contacting Last.fm endpoint.', 'err');
    }
  }

  async function handleLastFMTokenSubmit() {
    const token = (lfmTokenInput?.value || '').trim();
    if (!token) {
      setFeedback(lfmFeedback, 'Paste the authorization token first.', 'err');
      return;
    }
    try {
      const resp = await fetch('/api/lastfm/connect', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token }),
      });
      const result = await resp.json();
      if (!resp.ok || result.error) {
        setFeedback(lfmFeedback, result.error || 'Failed to connect Last.fm.', 'err');
        return;
      }
      if (lfmTokenInput) lfmTokenInput.value = '';
      setFeedback(lfmFeedback, `Connected to Last.fm as ${result.username || 'user'}.`, 'ok');
      window.showToast?.(`Connected to Last.fm as ${result.username || 'user'}`);
      await refreshLastFM();
    } catch (_) {
      setFeedback(lfmFeedback, 'Network error while verifying token.', 'err');
    }
  }

  async function handleLastFMDisconnect() {
    try {
      await fetch('/api/lastfm/disconnect', { method: 'POST', credentials: 'same-origin' });
      setFeedback(lfmFeedback, 'Disconnected from Last.fm.', 'ok');
      await refreshLastFM();
    } catch (_) {
      setFeedback(lfmFeedback, 'Could not disconnect Last.fm.', 'err');
    }
  }

  async function refreshDiscord() {
    if (!discordPill || !discordStatusText) return;
    try {
      const st = await fetch('/api/discord-rpc/status', { credentials: 'same-origin' }).then((r) => r.json());
      const enabled = !!st?.enabled;
      const connected = !!st?.connected;
      if (connected) {
        discordPill.className = 'settings-status-pill connected';
        discordStatusText.textContent = 'Connected';
      } else if (enabled) {
        discordPill.className = 'settings-status-pill warn';
        discordStatusText.textContent = 'Waiting for Discord';
      } else {
        discordPill.className = 'settings-status-pill';
        discordStatusText.textContent = 'Disabled';
      }
      if (discordToggleBtn) {
        discordToggleBtn.textContent = enabled ? 'Disable Discord RPC' : 'Enable Discord RPC';
      }
    } catch (_) {
      discordPill.className = 'settings-status-pill';
      discordStatusText.textContent = 'Unavailable';
    }
  }

  async function handleDiscordToggle() {
    try {
      await fetch('/api/discord-rpc/toggle', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      await refreshDiscord();
    } catch (_) {}
  }

  async function refreshCacheInfo() {
    if (!cacheStatsText) return;
    try {
      const info = await fetch('/api/stream-cache/info', { credentials: 'same-origin' }).then((r) => r.json());
      const mb = info.size_mb ?? (info.size_bytes ? (info.size_bytes / (1024 * 1024)).toFixed(2) : '0.0');
      const count = info.count ?? info.file_count ?? 0;
      const maxMb = info.max_size_mb ?? info.max_mb ?? 500;
      cacheStatsText.textContent = `${mb} MB used across ${count} cached stream(s) · Limit ${maxMb} MB`;
    } catch (_) {
      cacheStatsText.textContent = 'Unable to read stream cache stats.';
    }
  }

  async function handleClearCache() {
    setFeedback(cacheFeedback, '');
    try {
      const resp = await fetch('/api/stream-cache/clear', { method: 'POST', credentials: 'same-origin' });
      if (!resp.ok) {
        setFeedback(cacheFeedback, 'Could not clear stream cache.', 'err');
        return;
      }
      setFeedback(cacheFeedback, 'Stream cache cleared.', 'ok');
      window.showToast?.('Stream cache cleared');
      await refreshCacheInfo();
    } catch (_) {
      setFeedback(cacheFeedback, 'Network error clearing cache.', 'err');
    }
  }

  function open(tab = 'integrations') {
    if (!dialog) return;
    syncPerfButtons();
    setActiveTab(tab);
    if (!dialog.open) dialog.showModal();
  }

  function close() {
    if (dialog?.open) dialog.close();
  }

  // Zero-coupling screen-reader announcer for track changes
  function initTrackAnnouncer() {
    const titleEl = document.getElementById('now-title');
    const artistEl = document.getElementById('now-artist');
    const announcer = document.getElementById('sr-announcer');
    if (!titleEl || !announcer || typeof MutationObserver === 'undefined') return;

    let lastMsg = '';
    let timer = null;
    const obs = new MutationObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const title = (titleEl.textContent || '').trim();
        const artist = (artistEl?.textContent || '').trim();
        if (!title || title.toLowerCase() === 'not playing') return;
        const msg = artist && artist !== '-' ? `Now playing: ${title} by ${artist}` : `Now playing: ${title}`;
        if (msg !== lastMsg) {
          lastMsg = msg;
          announcer.textContent = msg;
        }
      }, 250);
    });
    obs.observe(titleEl, { childList: true, characterData: true, subtree: true });
  }

  function init() {
    document.getElementById('sidebar-settings-btn')?.addEventListener('click', () => open('integrations'));
    closeBtn?.addEventListener('click', close);
    dialog?.addEventListener('click', (e) => {
      if (e.target === dialog) close();
    });

    tabBtns.forEach((btn) => {
      btn.addEventListener('click', () => setActiveTab(btn.dataset.settingsTab));
    });

    perfBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        window.setLinusPerfMode?.(btn.dataset.perfMode);
        syncPerfButtons();
        window.showToast?.(`Performance mode: ${btn.textContent.trim()}`);
      });
    });

    document.querySelectorAll('[data-settings-trigger]').forEach((tile) => {
      tile.addEventListener('click', () => {
        const target = document.querySelector(tile.dataset.settingsTrigger);
        close();
        target?.click();
      });
    });

    lfmAuthBtn?.addEventListener('click', handleLastFMAuthorize);
    lfmTokenSubmitBtn?.addEventListener('click', handleLastFMTokenSubmit);
    lfmDisconnectBtn?.addEventListener('click', handleLastFMDisconnect);
    discordToggleBtn?.addEventListener('click', handleDiscordToggle);
    clearCacheBtn?.addEventListener('click', handleClearCache);

    // Ctrl+, opens Settings; '?' opens Shortcuts cheat sheet when not typing
    document.addEventListener('keydown', (e) => {
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      const isTyping = tag === 'input' || tag === 'textarea' || tag === 'select' || document.activeElement?.isContentEditable;
      if ((e.ctrlKey || e.metaKey) && e.key === ',') {
        e.preventDefault();
        open('integrations');
        return;
      }
      if (!isTyping && e.key === '?' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        open('shortcuts');
      }
    });

    initTrackAnnouncer();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  return { open, close, refreshLastFM, refreshDiscord, refreshCacheInfo };
})();
