// ============================================================
// Linus — Eclipse Fullscreen Visualizer Subsystem (static/eclipse.js)
// - Dense DPR-sharp radial spectrum ring around circular album art
// - Smoothly interpolated album-color audio-reactive edge glow
// - Bold uppercase kinetic lyrics with progressive word-by-word reveal
// - Bottom-left spinning concentric disc & curved clickable queue wheel
// Floats seamlessly over Linus's existing crossfade wallpaper system.
// ============================================================

(function () {
  'use strict';

  const BAR_COUNT = 96;
  const ARC_TRACK_LIMIT = 5;
  const SMOOTH_ATTACK = 0.48;
  const SMOOTH_DECAY = 0.16;
  const DEFAULT_RGB = [235, 165, 90];
  const DEFAULT_RGB_2 = [210, 110, 60];

  const barLevels = new Float32Array(BAR_COUNT);
  const binMap = new Uint16Array(BAR_COUNT);

  let rafId = null;
  let canvas = null;
  let ctx = null;
  let canvasLogicalSize = 0;

  // Color state (lerped smoothly across song changes)
  let currentRgb = [...DEFAULT_RGB];
  let targetRgb = [...DEFAULT_RGB];
  let currentRgb2 = [...DEFAULT_RGB_2];
  let targetRgb2 = [...DEFAULT_RGB_2];
  let lastPaletteTrackKey = '';

  // Energy smoothing
  let smoothBass = 0;
  let smoothEnergy = 0;
  let idlePhase = 0;
  let lastCssWriteTs = 0;
  let lastWrittenBass = -1;
  let lastWrittenEnergy = -1;
  let lastWrittenRgb = '';

  // Lyrics DOM state
  let lastLyricKey = '';
  let lastLineIdx = -2;
  let lastRevealedCount = -1;
  let lastCurrentWordIdx = -1;
  let lyricWordEls = [];

  // Queue wheel diff key
  let lastQueueCheckTs = 0;
  let lastQueueKey = '';
  let lastTrackId = '';

  // Precompute symmetric logarithmic frequency bin map for 256 bins (fftSize=512)
  function buildBinMap(binCount) {
    const half = BAR_COUNT / 2;
    const usableMax = Math.max(24, Math.floor(binCount * 0.62));
    for (let i = 0; i < half; i++) {
      const t = i / (half - 1);
      // Exponent biases detail toward bass & vocals where music energy lives
      const bin = Math.min(usableMax - 1, Math.floor(Math.pow(t, 1.55) * (usableMax - 2)) + 1);
      // Mirror symmetrically from bottom/top for balanced poster silhouette
      binMap[i] = bin;
      binMap[BAR_COUNT - 1 - i] = bin;
    }
  }
  buildBinMap(256);

  function getEl(id) {
    return document.getElementById(id);
  }

  function escapeStr(str) {
    if (typeof window.escapeHtml === 'function') return window.escapeHtml(str);
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function getArtworkForTrack(track) {
    if (!track) return '';
    if (track.artwork_url) return track.artwork_url;
    if (track.thumbnail) return track.thumbnail;
    if (track.thumbnail_url) return track.thumbnail_url;
    if (track.has_artwork && track.id && typeof window._encodeTrackIdHex === 'function') {
      return `/api/artwork/${window._encodeTrackIdHex(track.id)}`;
    }
    if (track.video_id) return `https://i.ytimg.com/vi/${track.video_id}/hqdefault.jpg`;
    if (track.id && String(track.id).startsWith('yt:')) {
      return `https://i.ytimg.com/vi/${String(track.id).replace('yt:', '')}/hqdefault.jpg`;
    }
    return '';
  }

  function getLiveQueue() {
    try {
      if (typeof queue !== 'undefined' && Array.isArray(queue)) return queue;
    } catch (_) {}
    if (Array.isArray(window.queue)) return window.queue;
    return [];
  }

  function getLiveIndex() {
    try {
      if (typeof currentIndex === 'number') return currentIndex;
    } catch (_) {}
    return typeof window.currentIndex === 'number' ? window.currentIndex : -1;
  }

  function getLiveLyricsData() {
    try {
      if (typeof currentLyricsData !== 'undefined' && currentLyricsData) return currentLyricsData;
    } catch (_) {}
    return window.currentLyricsData || null;
  }

  function getLiveLyricsOffset() {
    try {
      if (typeof currentLyricsOffset === 'number') return currentLyricsOffset;
    } catch (_) {}
    return typeof window.currentLyricsOffset === 'number' ? window.currentLyricsOffset : 0;
  }

  function getLiveAudio() {
    try {
      if (typeof audio !== 'undefined' && audio) return audio;
    } catch (_) {}
    return window.audio || document.getElementById('audio');
  }

  function getActiveTrack() {
    if (typeof window.getActivePlaybackTrack === 'function') {
      const t = window.getActivePlaybackTrack();
      if (t) return t;
    }
    const q = getLiveQueue();
    const idx = getLiveIndex();
    if (q.length && idx >= 0 && q[idx]) return q[idx];
    return window.currentActiveTrack || window._lastFullscreenTrack || null;
  }

  function isEclipseActive() {
    const fsPlayer = getEl('fs-player');
    return Boolean(
      fsPlayer &&
      fsPlayer.classList.contains('open') &&
      fsPlayer.getAttribute('data-mode') === 'eclipse'
    );
  }

  function resizeCanvas() {
    canvas = getEl('eclipse-ring-canvas');
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const size = Math.max(240, Math.round(rect.width || Math.min(window.innerHeight * 0.58, window.innerWidth * 0.44, 600)));
    const dpr = Math.min(window.devicePixelRatio || 1, document.documentElement.classList.contains('perf-lite') ? 1 : 2);
    const targetPx = Math.round(size * dpr);
    if (canvas.width !== targetPx || canvas.height !== targetPx || canvasLogicalSize !== size) {
      canvas.width = targetPx;
      canvas.height = targetPx;
      canvasLogicalSize = size;
    }
    ctx = canvas.getContext('2d');
    if (ctx) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
  }

  function syncPlayHintIcon() {
    const aud = getLiveAudio();
    const hintIcon = document.querySelector('#eclipse-art-wrap .eclipse-art-play-hint i');
    if (!hintIcon || !aud) return;
    const playing = !aud.paused;
    hintIcon.className = playing ? 'ph-fill ph-pause' : 'ph-fill ph-play';
  }

  function updateEclipsePalette(track, artworkUrl) {
    const key = `${track?.id || ''}|${artworkUrl || ''}`;
    if (key === lastPaletteTrackKey) return;
    lastPaletteTrackKey = key;

    if (typeof window.extractArtworkPalette === 'function') {
      window.extractArtworkPalette(artworkUrl, track).then((pal) => {
        if (lastPaletteTrackKey !== key || !pal) return;
        if (Array.isArray(pal.primary) && pal.primary.length === 3) {
          targetRgb = pal.primary.map(v => Math.max(0, Math.min(255, Math.round(v))));
        }
        if (Array.isArray(pal.secondary) && pal.secondary.length === 3) {
          targetRgb2 = pal.secondary.map(v => Math.max(0, Math.min(255, Math.round(v))));
        }
      }).catch(() => {});
    } else if (window._currentChameleonPalette?.primary) {
      targetRgb = [...window._currentChameleonPalette.primary];
      targetRgb2 = [...(window._currentChameleonPalette.secondary || targetRgb)];
    }
  }

  function updateEclipseUI(track) {
    if (!track) track = getActiveTrack();
    if (!track) return;

    const artworkUrl = getArtworkForTrack(track);
    const hasArt = Boolean(artworkUrl);
    const letter = (track.title || '♪').slice(0, 1).toUpperCase();

    // Update center artwork
    const artImg = getEl('eclipse-album-art');
    const artLetter = getEl('eclipse-album-letter');
    if (artImg && artLetter) {
      if (hasArt) {
        if (artImg.getAttribute('src') !== artworkUrl) artImg.src = artworkUrl;
        artImg.classList.remove('hidden');
        artLetter.classList.add('hidden');
      } else {
        artImg.classList.add('hidden');
        artImg.removeAttribute('src');
        artLetter.textContent = letter;
        artLetter.classList.remove('hidden');
      }
    }

    // Update bottom-left wheel hub artwork
    const wheelImg = getEl('eclipse-wheel-art');
    const wheelLetter = getEl('eclipse-wheel-letter');
    if (wheelImg && wheelLetter) {
      if (hasArt) {
        if (wheelImg.getAttribute('src') !== artworkUrl) wheelImg.src = artworkUrl;
        wheelImg.classList.remove('hidden');
        wheelLetter.classList.add('hidden');
      } else {
        wheelImg.classList.add('hidden');
        wheelImg.removeAttribute('src');
        wheelLetter.textContent = letter;
        wheelLetter.classList.remove('hidden');
      }
    }

    // Track meta pill
    const metaTitle = getEl('eclipse-meta-title');
    const metaArtist = getEl('eclipse-meta-artist');
    if (metaTitle) metaTitle.textContent = track.title || 'Unknown Title';
    if (metaArtist) metaArtist.textContent = track.artist || 'Unknown Artist';

    // Reset lyrics cache if track changed
    const nextTrackId = String(track.id || track.title || '');
    if (nextTrackId !== lastTrackId) {
      lastTrackId = nextTrackId;
      lastLyricKey = '';
      lastLineIdx = -2;
      lastRevealedCount = -1;
      lastCurrentWordIdx = -1;
    }

    updateEclipsePalette(track, artworkUrl);
    renderQueueWheel();
    updateEclipseLyrics();
    syncPlayHintIcon();
  }

  function renderQueueWheel() {
    const arcEl = getEl('eclipse-wheel-arc');
    if (!arcEl) return;

    const q = getLiveQueue();
    const curIdx = getLiveIndex();
    if (!q.length) {
      if (lastQueueKey !== 'empty') {
        arcEl.innerHTML = '';
        lastQueueKey = 'empty';
      }
      return;
    }

    const startIdx = curIdx >= 0 ? curIdx : 0;
    const upcoming = [];
    const maxItems = Math.min(ARC_TRACK_LIMIT, Math.max(0, q.length - 1));
    for (let step = 1; step <= maxItems; step++) {
      const idx = (startIdx + step) % q.length;
      if (q[idx]) upcoming.push(q[idx]);
    }

    const key = `${startIdx}|${upcoming.map(t => t.id || t.title).join(',')}`;
    if (key === lastQueueKey) return;
    lastQueueKey = key;

    if (!upcoming.length) {
      arcEl.innerHTML = '';
      return;
    }

    // Fan tracks cleanly in the upper-right quadrant radiating from bottom-left disc
    const startAngle = -68;
    const endAngle = 10;
    const count = upcoming.length;

    arcEl.innerHTML = upcoming.map((t, i) => {
      const ratio = count === 1 ? 0.5 : i / (count - 1);
      const angle = (startAngle + (endAngle - startAngle) * ratio).toFixed(1);
      const dist = Math.round(68 + (count > 3 ? (i % 2) * 3 : 0));
      const opacity = (0.94 - i * 0.1).toFixed(2);
      const art = getArtworkForTrack(t);
      const letter = escapeStr((t.title || '♪').slice(0, 1).toUpperCase());
      const thumbHtml = art
        ? `<span class="eclipse-arc-thumb"><img src="${escapeStr(art)}" alt="" referrerpolicy="no-referrer" loading="lazy"></span>`
        : `<span class="eclipse-arc-thumb">${letter}</span>`;
      const safeId = escapeStr(t.id || '');
      const title = escapeStr(t.title || 'Unknown');
      const artist = escapeStr(t.artist || '');
      return `
        <button type="button" class="eclipse-arc-item" role="listitem"
          data-track-id="${safeId}"
          title="Play: ${title}${artist ? ' — ' + artist : ''}"
          style="--arc-angle:${angle}deg;--arc-dist:${dist}px;--arc-opacity:${opacity};">
          ${thumbHtml}
          <span class="eclipse-arc-text">
            <span class="eclipse-arc-title">${title}</span>
            ${artist ? `<span class="eclipse-arc-artist">${artist}</span>` : ''}
          </span>
        </button>`;
    }).join('');
  }

  function updateEclipseLyrics() {
    const display = getEl('eclipse-lyrics-display');
    if (!display) return;

    const ldata = getLiveLyricsData();
    const aud = getLiveAudio();
    const curTime = aud ? (aud.currentTime || 0) : 0;
    const offset = getLiveLyricsOffset();
    const effTime = curTime - offset;

    if (!ldata || !ldata.found) {
      if (lastLyricKey !== 'none') {
        lastLyricKey = 'none';
        lastLineIdx = -2;
        lyricWordEls = [];
        display.classList.remove('is-plain');
        display.innerHTML = '';
      }
      return;
    }

    // Plain (unsynced) lyrics fallback
    if (!ldata.synced || !Array.isArray(ldata.lines) || !ldata.lines.length) {
      const plainKey = `plain:${(ldata.plain || '').slice(0, 40)}`;
      if (lastLyricKey !== plainKey) {
        lastLyricKey = plainKey;
        lastLineIdx = -2;
        lyricWordEls = [];
        display.classList.add('is-plain');
        const firstLine = String(ldata.plain || '')
          .split('\n')
          .map(s => s.trim())
          .find(Boolean) || '';
        display.textContent = firstLine ? firstLine.slice(0, 90) : '';
      }
      return;
    }

    const lines = ldata.lines;
    let activeIdx = -1;
    for (let i = 0; i < lines.length; i++) {
      if (effTime >= lines[i].time) activeIdx = i;
      else break;
    }

    const sourceKey = `sync:${lines.length}:${lines[0]?.text || ''}`;
    if (sourceKey !== lastLyricKey) {
      lastLyricKey = sourceKey;
      lastLineIdx = -2;
      display.classList.remove('is-plain');
    }

    // Instrumental intro before first lyric line
    if (activeIdx < 0) {
      if (lastLineIdx !== -1) {
        lastLineIdx = -1;
        lastRevealedCount = -1;
        lastCurrentWordIdx = -1;
        lyricWordEls = [];
        display.innerHTML = '';
      }
      return;
    }

    const activeLine = lines[activeIdx];
    const lineText = String(activeLine?.text || '').trim();
    const nextLineText = String(lines[activeIdx + 1]?.text || '').trim();

    if (activeIdx !== lastLineIdx) {
      lastLineIdx = activeIdx;
      lastRevealedCount = -1;
      lastCurrentWordIdx = -1;

      if (!lineText || lineText === '♪') {
        lyricWordEls = [];
        display.innerHTML = '<span class="ecl-word is-revealed is-current">♪</span>';
        return;
      }

      const words = lineText.split(/\s+/).filter(Boolean);
      const wordsHtml = words
        .map(w => `<span class="ecl-word">${escapeStr(w)}</span>`)
        .join(' ');
      const nextHtml = nextLineText && nextLineText !== '♪'
        ? `<span class="eclipse-lyrics-next">${escapeStr(nextLineText)}</span>`
        : '';

      display.innerHTML = `${wordsHtml}${nextHtml}`;
      lyricWordEls = Array.from(display.querySelectorAll('.ecl-word'));
    }

    // Progressive word-by-word reveal across line duration
    if (!lyricWordEls.length) return;
    const lineStart = activeLine.time;
    const nextTime = lines[activeIdx + 1]?.time;
    // Clamp duration nicely so words stay snappy even before a long instrumental gap
    const rawDur = (typeof nextTime === 'number' && nextTime > lineStart)
      ? nextTime - lineStart
      : Math.max(2.2, lyricWordEls.length * 0.42);
    const activeWindow = Math.min(rawDur * 0.88, Math.max(1.1, lyricWordEls.length * 0.62));
    const progress = Math.max(0, Math.min(1, (effTime - lineStart) / activeWindow));

    const total = lyricWordEls.length;
    const revealedCount = Math.min(total, Math.max(1, Math.ceil(progress * total)));
    const currentIdx = Math.min(total - 1, Math.floor(progress * total));

    if (revealedCount !== lastRevealedCount || currentIdx !== lastCurrentWordIdx) {
      lastRevealedCount = revealedCount;
      lastCurrentWordIdx = currentIdx;
      for (let i = 0; i < total; i++) {
        const el = lyricWordEls[i];
        el.classList.toggle('is-revealed', i < revealedCount);
        el.classList.toggle('is-current', i === currentIdx);
      }
    }
  }

  function renderRadialRing(bass, energy, audioData, isPlaying) {
    if (!ctx || !canvas) resizeCanvas();
    if (!ctx || !canvas) return;

    const size = canvasLogicalSize || 420;
    const cx = size / 2;
    const cy = size / 2;
    // Align ring start precisely around the outer rim of the circular album art (44% diameter -> 22% radius)
    const artRadius = size * 0.22;
    const baseRadius = artRadius + Math.max(6, size * 0.018) + bass * (size * 0.012);
    const maxBarLen = size * 0.24;

    ctx.clearRect(0, 0, size, size);

    const [r, g, b] = currentRgb.map(Math.round);
    const [r2, g2, b2] = currentRgb2.map(Math.round);

    // 1. Soft atmospheric inner halo behind the ring
    const haloGrad = ctx.createRadialGradient(cx, cy, artRadius * 0.9, cx, cy, baseRadius + maxBarLen * 0.92);
    haloGrad.addColorStop(0, `rgba(${r}, ${g}, ${b}, ${(0.2 + bass * 0.26).toFixed(3)})`);
    haloGrad.addColorStop(0.55, `rgba(${r2}, ${g2}, ${b2}, ${(0.08 + energy * 0.1).toFixed(3)})`);
    haloGrad.addColorStop(1, 'rgba(0, 0, 0, 0)');
    ctx.fillStyle = haloGrad;
    ctx.beginPath();
    ctx.arc(cx, cy, baseRadius + maxBarLen * 0.92, 0, Math.PI * 2);
    ctx.fill();

    // 2. Subtle luminous rim circle underneath bar roots
    ctx.beginPath();
    ctx.arc(cx, cy, baseRadius - 2, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(255, 246, 228, ${(0.24 + bass * 0.34).toFixed(3)})`;
    ctx.lineWidth = 1.4;
    ctx.stroke();

    // 3. Dense radial bars (2-pass: soft album-colored bloom, then crisp luminous core)
    const step = (Math.PI * 2) / BAR_COUNT;
    const barWidth = Math.max(2, (size / 480) * 3.1);
    const startAngleOffset = -Math.PI / 2;

    if (audioData && audioData.length && binMap[BAR_COUNT - 1] >= audioData.length) {
      buildBinMap(audioData.length);
    }

    // Update smoothed bar envelopes
    for (let i = 0; i < BAR_COUNT; i++) {
      let target = 0;
      if (isPlaying && audioData && audioData.length) {
        const bin = binMap[i];
        const raw = (audioData[bin] || 0) / 255;
        // Slight neighbor blend keeps ring silky without jagged spikes
        const prev = (audioData[Math.max(0, bin - 1)] || 0) / 255;
        const next = (audioData[Math.min(audioData.length - 1, bin + 1)] || 0) / 255;
        const blended = raw * 0.62 + (prev + next) * 0.19;
        // Curve amplifies delicate musical motion and keeps peaks dramatic
        target = Math.pow(blended, 1.15);
      } else {
        // Gentle resting silhouette when paused
        target = 0.055 + 0.025 * Math.sin(idlePhase * 1.4 + i * 0.26);
      }

      const cur = barLevels[i];
      barLevels[i] = target > cur
        ? cur + (target - cur) * SMOOTH_ATTACK
        : cur + (target - cur) * SMOOTH_DECAY;
    }

    ctx.save();
    ctx.translate(cx, cy);
    ctx.lineCap = 'round';

    // Outer bloom stroke pass (layered alpha strokes — identical warm glow without expensive shadowBlur)
    ctx.beginPath();
    for (let i = 0; i < BAR_COUNT; i++) {
      const level = barLevels[i];
      const len = Math.max(5, level * maxBarLen);
      const angle = startAngleOffset + i * step;
      const cos = Math.cos(angle);
      const sin = Math.sin(angle);
      ctx.moveTo(cos * baseRadius, sin * baseRadius);
      ctx.lineTo(cos * (baseRadius + len), sin * (baseRadius + len));
    }
    ctx.strokeStyle = `rgba(${r}, ${g}, ${b}, ${(0.18 + energy * 0.16).toFixed(3)})`;
    ctx.lineWidth = barWidth * 3.8;
    ctx.stroke();
    ctx.strokeStyle = `rgba(${r}, ${g}, ${b}, ${(0.42 + energy * 0.34).toFixed(3)})`;
    ctx.lineWidth = barWidth * 2.1;
    ctx.stroke();

    // Crisp cream-white core bars pass
    ctx.strokeStyle = `rgba(255, 250, 238, ${(isPlaying ? 0.84 + energy * 0.16 : 0.45).toFixed(3)})`;
    ctx.lineWidth = barWidth;
    ctx.stroke();

    ctx.restore();
  }

  function frame() {
    if (document.hidden || !isEclipseActive()) {
      rafId = null;
      return;
    }

    rafId = requestAnimationFrame(frame);

    const aud = getLiveAudio();
    const isPlaying = Boolean(aud && !aud.paused);
    const fsPlayer = getEl('fs-player');
    idlePhase += 0.025;

    // Smoothly interpolate edge glow palette toward active album art color
    for (let c = 0; c < 3; c++) {
      currentRgb[c] += (targetRgb[c] - currentRgb[c]) * 0.045;
      currentRgb2[c] += (targetRgb2[c] - currentRgb2[c]) * 0.045;
    }

    // Grab high-res analyser (256 bins) with automatic fallback to standard analyser (32 bins)
    const analyserNode = window.hdAnalyser || window.analyser || null;
    const dataArr = window.hdAnalyser ? window.hdAudioDataArray : window.audioDataArray;

    let rawBass = 0;
    let rawEnergy = 0;

    if (isPlaying && analyserNode && dataArr) {
      analyserNode.getByteFrequencyData(dataArr);
      const bassEnd = Math.min(dataArr.length, window.hdAnalyser ? 10 : 4);
      let bSum = 0;
      for (let i = 0; i < bassEnd; i++) bSum += dataArr[i];
      rawBass = (bSum / Math.max(1, bassEnd)) / 255;

      let eSum = 0;
      const eEnd = Math.min(dataArr.length, Math.floor(dataArr.length * 0.55));
      for (let i = 0; i < eEnd; i++) eSum += dataArr[i];
      rawEnergy = (eSum / Math.max(1, eEnd)) / 255;
    } else if (isPlaying) {
      rawBass = 0.25 + 0.12 * Math.sin(idlePhase * 3.1);
      rawEnergy = 0.28 + 0.1 * Math.cos(idlePhase * 2.2);
    }

    // Smooth bass & energy curves for organic lighting feel
    smoothBass += (rawBass - smoothBass) * (rawBass > smoothBass ? 0.36 : 0.12);
    smoothEnergy += (rawEnergy - smoothEnergy) * (rawEnergy > smoothEnergy ? 0.24 : 0.08);

    // Throttle CSS custom property writes (~25fps) & skip unchanged values to reduce style recalculation
    const nowTs = performance.now();
    if (fsPlayer && nowTs - lastCssWriteTs >= 38) {
      const rgbStr = `${Math.round(currentRgb[0])}, ${Math.round(currentRgb[1])}, ${Math.round(currentRgb[2])}`;
      const bassChanged = Math.abs(smoothBass - lastWrittenBass) >= 0.008;
      const energyChanged = Math.abs(smoothEnergy - lastWrittenEnergy) >= 0.008;
      const rgbChanged = rgbStr !== lastWrittenRgb;
      if (bassChanged || energyChanged || rgbChanged) {
        lastCssWriteTs = nowTs;
        if (rgbChanged) {
          lastWrittenRgb = rgbStr;
          fsPlayer.style.setProperty('--eclipse-rgb', rgbStr);
          fsPlayer.style.setProperty('--eclipse-rgb-2', `${Math.round(currentRgb2[0])}, ${Math.round(currentRgb2[1])}, ${Math.round(currentRgb2[2])}`);
        }
        if (bassChanged) {
          lastWrittenBass = smoothBass;
          fsPlayer.style.setProperty('--eclipse-bass', smoothBass.toFixed(3));
        }
        if (energyChanged) {
          lastWrittenEnergy = smoothEnergy;
          fsPlayer.style.setProperty('--eclipse-energy', smoothEnergy.toFixed(3));
        }
      }
    }

    renderRadialRing(smoothBass, smoothEnergy, isPlaying ? dataArr : null, isPlaying);
    if (isPlaying) {
      updateEclipseLyrics();
    }
    if (nowTs - lastQueueCheckTs >= 1200) {
      lastQueueCheckTs = nowTs;
      renderQueueWheel();
    }
  }

  function startEclipseLoop() {
    if (!isEclipseActive()) {
      stopEclipseLoop();
      return;
    }
    if (typeof window.initAudioContext === 'function') window.initAudioContext();
    if (window.audioCtx && window.audioCtx.state === 'suspended') {
      window.audioCtx.resume().catch(() => {});
    }
    resizeCanvas();
    updateEclipseUI();
    if (!rafId && !document.hidden) {
      rafId = requestAnimationFrame(frame);
    }
  }

  function stopEclipseLoop() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
  }

  function bindEclipseEvents() {
    // Center disc click toggles play/pause (only while Eclipse fullscreen is open)
    getEl('eclipse-art-wrap')?.addEventListener('click', (e) => {
      if (!isEclipseActive()) return;
      e.stopPropagation();
      if (typeof window.togglePlayGlobal === 'function') window.togglePlayGlobal();
    });

    // Bottom-left spinning hub click toggles play/pause (only while Eclipse fullscreen is open)
    getEl('eclipse-wheel-hub')?.addEventListener('click', (e) => {
      if (!isEclipseActive()) return;
      e.stopPropagation();
      if (typeof window.togglePlayGlobal === 'function') window.togglePlayGlobal();
    });

    // Event delegation on curved queue wheel items (only while Eclipse fullscreen is open)
    getEl('eclipse-wheel-arc')?.addEventListener('click', (e) => {
      if (!isEclipseActive()) return;
      const btn = e.target.closest('.eclipse-arc-item');
      if (!btn) return;
      e.stopPropagation();
      const id = btn.getAttribute('data-track-id');
      if (!id) return;
      if (typeof window.playById === 'function') {
        window.playById(id);
      } else if (typeof playById === 'function') {
        playById(id);
      }
    });

    window.addEventListener('resize', () => {
      if (isEclipseActive()) resizeCanvas();
    });

    document.addEventListener('visibilitychange', () => {
      if (document.hidden) stopEclipseLoop();
      else if (isEclipseActive()) startEclipseLoop();
    });

    const aud = getLiveAudio();
    if (aud) {
      aud.addEventListener('play', syncPlayHintIcon);
      aud.addEventListener('playing', () => {
        syncPlayHintIcon();
        if (isEclipseActive()) startEclipseLoop();
      });
      aud.addEventListener('pause', syncPlayHintIcon);
      aud.addEventListener('seeked', () => {
        if (isEclipseActive()) updateEclipseLyrics();
      });
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    bindEclipseEvents();
    if (isEclipseActive()) startEclipseLoop();
  });

  // Expose public hooks for fullscreen.js
  window.startEclipseLoop = startEclipseLoop;
  window.stopEclipseLoop = stopEclipseLoop;
  window.updateEclipseUI = updateEclipseUI;
  window.resizeEclipseCanvas = resizeCanvas;
})();
