// ============================================================================
// Linus — Spotify-Style Singer Onboarding Modal Controller (static/onboarding.js)
// Self-contained, fault-isolated module exposing window.LinusOnboarding
// ============================================================================

(function () {
  'use strict';

  const escapeHtml = window.escapeHtml || (v => String(v).replace(/[&<>'"]/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  }[c])));

  const safeApi = async (url, opts = {}) => {
    if (typeof window.api === 'function') {
      return await window.api(url, opts);
    }
    const res = await fetch(url, {
      headers: { 'Content-Type': 'application/json' },
      ...opts,
    });
    return await res.json();
  };

  const safeNotify = msg => {
    if (typeof window.notify === 'function') window.notify(msg);
  };

  let _allArtists = [];
  let _liveArtists = [];
  let _categories = ['All'];
  let _activeCategory = 'All';
  let _searchQuery = '';
  let _selected = [];
  let _isSubmitting = false;
  let _onCompleteCallback = null;
  let _bound = false;
  let _searchDebounceTimer = null;
  let _searchAbortController = null;

  function _getInitials(name) {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '♪';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function _isSelected(name) {
    const low = String(name || '').trim().toLowerCase();
    return _selected.some(s => s.toLowerCase() === low);
  }

  function _toggleArtist(name) {
    const clean = String(name || '').trim();
    if (!clean) return;
    const low = clean.toLowerCase();
    const idx = _selected.findIndex(s => s.toLowerCase() === low);
    if (idx >= 0) {
      _selected.splice(idx, 1);
    } else {
      if (_selected.length >= 12) {
        safeNotify('You can select up to 12 singers.');
        return;
      }
      _selected.push(clean);
    }
    _renderSelectedBar();
    _renderArtistGrid();
  }

  function _renderCategories() {
    const wrap = document.getElementById('taste-category-pills');
    if (!wrap) return;
    wrap.innerHTML = _categories.map(cat => {
      const active = cat === _activeCategory ? 'active' : '';
      return `<button type="button" class="taste-cat-pill ${active}" data-cat="${escapeHtml(cat)}">${escapeHtml(cat)}</button>`;
    }).join('');

    wrap.querySelectorAll('.taste-cat-pill').forEach(btn => {
      btn.addEventListener('click', () => {
        _activeCategory = btn.dataset.cat || 'All';
        _renderCategories();
        _renderArtistGrid();
      });
    });
  }

  function _renderSelectedBar() {
    const countEl = document.getElementById('taste-selected-count');
    const pillsEl = document.getElementById('taste-selected-pills');
    const submitBtn = document.getElementById('taste-submit-btn');
    const submitLabel = document.getElementById('taste-submit-label');

    const count = _selected.length;
    if (countEl) {
      countEl.textContent = count >= 3
        ? `${count} selected — great mix!`
        : `${count} selected (3+ recommended)`;
    }

    if (pillsEl) {
      pillsEl.innerHTML = _selected.map(name => `
        <button type="button" class="taste-selected-chip" data-name="${escapeHtml(name)}" title="Remove ${escapeHtml(name)}">
          <span>${escapeHtml(name)}</span>
          <i class="ph-bold ph-x"></i>
        </button>
      `).join('');

      pillsEl.querySelectorAll('.taste-selected-chip').forEach(chip => {
        chip.addEventListener('click', () => _toggleArtist(chip.dataset.name));
      });
    }

    if (submitBtn && submitLabel && !_isSubmitting) {
      submitBtn.disabled = count === 0;
      if (count === 0) {
        submitLabel.textContent = 'Pick at least 1 singer';
      } else if (count < 3) {
        submitLabel.textContent = `Build My Sanctuary (${count} picked)`;
      } else {
        submitLabel.textContent = `Build My Sanctuary (${count} singers)`;
      }
    }
  }

  function _renderArtistGrid() {
    const grid = document.getElementById('taste-artist-grid');
    const customBtn = document.getElementById('taste-add-custom-btn');
    const customPreview = document.getElementById('taste-custom-name-preview');
    if (!grid) return;

    const q = _searchQuery.trim().toLowerCase();
    const presetFiltered = _allArtists.filter(a => {
      if (_activeCategory !== 'All' && a.category !== _activeCategory) return false;
      if (q) {
        const hay = `${a.name} ${a.category} ${(a.genres || []).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    // Merge compact live search hits (deduped) when typing >= 2 chars
    const seenNames = new Set(presetFiltered.map(a => a.name.toLowerCase()));
    const merged = [...presetFiltered];
    if (q.length >= 2 && _liveArtists.length) {
      for (const live of _liveArtists) {
        const low = (live.name || '').toLowerCase();
        if (low && !seenNames.has(low)) {
          seenNames.add(low);
          merged.push({
            name: live.name,
            category: live.genre || 'Artist',
            genres: [live.genre || 'Artist'],
            image_url: live.image_url || '',
            accent: '#6366f1',
          });
        }
      }
    }

    if (customBtn && customPreview) {
      const exactMatch = merged.some(a => a.name.toLowerCase() === q) || _isSelected(_searchQuery.trim());
      if (_searchQuery.trim().length >= 2 && !exactMatch) {
        customPreview.textContent = _searchQuery.trim();
        customBtn.classList.remove('hidden');
      } else {
        customBtn.classList.add('hidden');
      }
    }

    if (!merged.length) {
      grid.innerHTML = `
        <div style="grid-column:1/-1;text-align:center;padding:24px;color:var(--text-muted);font-size:0.88rem;">
          No preset singer matched "${escapeHtml(_searchQuery)}". Use <strong>Add "${escapeHtml(_searchQuery.trim())}"</strong> above to include them!
        </div>
      `;
      return;
    }

    grid.innerHTML = merged.map(a => {
      const sel = _isSelected(a.name) ? 'selected' : '';
      const accent = a.accent || '#e5a95d';
      const genre = (a.genres && a.genres[0]) ? a.genres[0] : a.category;
      const initials = escapeHtml(_getInitials(a.name));
      const avatarContent = a.image_url
        ? `<img src="${escapeHtml(a.image_url)}" alt="${escapeHtml(a.name)}" loading="lazy" decoding="async" class="taste-artist-photo" onerror="this.remove();" /><span>${initials}</span>`
        : initials;
      return `
        <button type="button" class="taste-artist-card ${sel}" data-name="${escapeHtml(a.name)}">
          <span class="taste-artist-check"><i class="ph-bold ph-check"></i></span>
          <div class="taste-artist-avatar" style="background:linear-gradient(135deg, ${escapeHtml(accent)}, rgba(24,24,36,0.9));">
            ${avatarContent}
          </div>
          <span class="taste-artist-name">${escapeHtml(a.name)}</span>
          <span class="taste-artist-genre">${escapeHtml(genre)}</span>
        </button>
      `;
    }).join('');

    grid.querySelectorAll('.taste-artist-card').forEach(card => {
      card.addEventListener('click', () => _toggleArtist(card.dataset.name));
    });
  }

  async function _loadArtistsCatalog() {
    if (_allArtists.length > 0) return;
    try {
      const res = await safeApi('/api/onboarding/artists');
      if (res && res.status === 'success') {
        _allArtists = Array.isArray(res.artists) ? res.artists : [];
        _categories = Array.isArray(res.categories) && res.categories.length ? res.categories : ['All'];
      }
    } catch (err) {
      console.warn('[Onboarding] Failed to load artist catalog:', err);
    }
  }

  function _bindEventsOnce() {
    if (_bound) return;
    _bound = true;

    const searchInput = document.getElementById('taste-artist-search');
    if (searchInput) {
      searchInput.addEventListener('input', () => {
        _searchQuery = searchInput.value || '';
        _liveArtists = [];
        _renderArtistGrid();

        if (_searchDebounceTimer) clearTimeout(_searchDebounceTimer);
        const trimmed = _searchQuery.trim();
        if (trimmed.length < 2) {
          if (_searchAbortController) _searchAbortController.abort();
          return;
        }
        _searchDebounceTimer = setTimeout(async () => {
          if (_searchAbortController) _searchAbortController.abort();
          _searchAbortController = new AbortController();
          try {
            const res = await fetch(`/api/onboarding/artist-search?q=${encodeURIComponent(trimmed)}`, {
              signal: _searchAbortController.signal,
            });
            if (!res.ok) return;
            const data = await res.json();
            if (data && data.status === 'success' && Array.isArray(data.artists)) {
              _liveArtists = data.artists;
              _renderArtistGrid();
            }
          } catch (e) {
            // Aborted or offline — silent fallback to presets + custom button
          }
        }, 320);
      });
    }

    const customBtn = document.getElementById('taste-add-custom-btn');
    if (customBtn) {
      customBtn.addEventListener('click', () => {
        const name = (document.getElementById('taste-artist-search')?.value || '').trim();
        if (name.length >= 2) {
          _toggleArtist(name);
          if (searchInput) searchInput.value = '';
          _searchQuery = '';
          _renderArtistGrid();
        }
      });
    }

    document.getElementById('taste-onboarding-close')?.addEventListener('click', closeModal);
    document.getElementById('taste-skip-btn')?.addEventListener('click', () => _submitSeeds(true));
    document.getElementById('taste-submit-btn')?.addEventListener('click', () => _submitSeeds(false));
  }

  async function _submitSeeds(skipped = false) {
    if (_isSubmitting) return;
    if (!skipped && _selected.length === 0) return;

    _isSubmitting = true;
    const submitBtn = document.getElementById('taste-submit-btn');
    const submitLabel = document.getElementById('taste-submit-label');
    const skipBtn = document.getElementById('taste-skip-btn');
    if (submitBtn) submitBtn.disabled = true;
    if (skipBtn) skipBtn.disabled = true;
    if (submitLabel) {
      submitLabel.textContent = skipped ? 'Opening sanctuary...' : 'Tuning your frequency...';
    }

    try {
      const res = await safeApi('/api/onboarding/seeds', {
        method: 'POST',
        body: JSON.stringify({
          artists: skipped ? [] : _selected,
          skipped: Boolean(skipped),
        }),
      });
      if (res && res.status === 'success') {
        window._linusOnboardingActive = false;
        closeModal();
        if (!skipped) {
          safeNotify(`✨ Sanctuary tuned to ${_selected.slice(0, 2).join(', ')}${_selected.length > 2 ? ' & more' : ''}!`);
        }
        if (typeof _onCompleteCallback === 'function') {
          _onCompleteCallback(res);
        } else if (typeof window.loadDashboardRecommendations === 'function') {
          await window.loadDashboardRecommendations(false, true);
        }
        if (typeof window._linusDeferredTour === 'function') {
          const runTour = window._linusDeferredTour;
          window._linusDeferredTour = null;
          setTimeout(runTour, 450);
        }
      } else {
        safeNotify('⚠️ Could not save your singer picks. Please try again.');
      }
    } catch (err) {
      console.error('[Onboarding] Submit failed:', err);
      safeNotify('⚠️ Network error while saving preferences.');
    } finally {
      _isSubmitting = false;
      if (skipBtn) skipBtn.disabled = false;
      _renderSelectedBar();
    }
  }

  async function openModal(options = {}) {
    const modal = document.getElementById('taste-onboarding-modal');
    if (!modal) return;
    _onCompleteCallback = typeof options.onComplete === 'function' ? options.onComplete : null;

    _bindEventsOnce();
    await _loadArtistsCatalog();

    if (Array.isArray(options.initialArtists)) {
      _selected = [...options.initialArtists];
    } else {
      try {
        const status = await safeApi('/api/onboarding/status');
        if (status && Array.isArray(status.seed_artists) && status.seed_artists.length) {
          _selected = [...status.seed_artists];
        }
      } catch (e) {}
    }

    _activeCategory = 'All';
    _searchQuery = '';
    const searchInput = document.getElementById('taste-artist-search');
    if (searchInput) searchInput.value = '';

    _renderCategories();
    _renderSelectedBar();
    _renderArtistGrid();

    if (typeof modal.showModal === 'function') {
      if (!modal.open) modal.showModal();
    } else {
      modal.setAttribute('open', '');
    }
  }

  function closeModal() {
    window._linusOnboardingActive = false;
    _liveArtists = [];
    if (_searchAbortController) {
      _searchAbortController.abort();
      _searchAbortController = null;
    }
    const modal = document.getElementById('taste-onboarding-modal');
    if (!modal) return;
    if (typeof modal.close === 'function') {
      if (modal.open) modal.close();
    } else {
      modal.removeAttribute('open');
    }
    if (typeof window._linusDeferredTour === 'function') {
      const runTour = window._linusDeferredTour;
      window._linusDeferredTour = null;
      setTimeout(runTour, 450);
    }
  }

  async function checkAndLaunch(options = {}) {
    try {
      const status = await safeApi('/api/onboarding/status');
      if (status && status.needs_onboarding) {
        window._linusOnboardingActive = true;
        await openModal(options);
        return true;
      }
    } catch (err) {
      window._linusOnboardingActive = false;
      console.warn('[Onboarding] Status check skipped:', err);
    }
    return false;
  }

  // Auto-check on first launch once DOM is ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      setTimeout(() => checkAndLaunch(), 450);
    });
  } else {
    setTimeout(() => checkAndLaunch(), 450);
  }

  window.LinusOnboarding = {
    open: openModal,
    close: closeModal,
    checkAndLaunch,
    getSelected: () => [..._selected],
  };
})();
