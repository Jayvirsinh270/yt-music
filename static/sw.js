/**
 * sw.js — Linus Music Player Service Worker
 *
 * Strategy:
 *  - App Shell (HTML, CSS, JS): Network-first with cache fallback (always loads latest updates)
 *  - API calls: Network-only (live data)
 *  - Audio/media/video: Network-only (streaming)
 */

const CACHE_NAME = 'linus-shell-v8';

const SHELL_URLS = [
  '/static/tokens.css',
  '/static/styles.css',
  '/static/dj_styles.css',
  '/static/tour.css',
  '/static/artist_hub.css',
  '/static/auth.css',
  '/static/podcasts.css',
  '/static/onboarding.css',
  '/static/eclipse.css',
  '/static/settings.css',
  '/static/app.js',
  '/static/dj_engine.js',
  '/static/dj_ui.js',
  '/static/connect.js',
  '/static/waveform.js',
  '/static/youtube.js',
  '/static/audio_dsp.js',
  '/static/keyboard.js',
  '/static/command_palette.js',
  '/static/visualizers.js',
  '/static/eclipse.js',
  '/static/fullscreen.js',
  '/static/theme_studio.js',
  '/static/recommendations.js',
  '/static/discord_rpc.js',
  '/static/smart_playlists.js',
  '/static/tour.js',
  '/static/lastfm.js',
  '/static/artist_hub.js',
  '/static/auth.js',
  '/static/podcasts.js',
  '/static/onboarding.js',
  '/static/settings.js',
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return Promise.allSettled(
        SHELL_URLS.map((url) =>
          fetch(url, { cache: 'no-cache' })
            .then((resp) => (resp && resp.ok ? cache.put(url, resp) : null))
            .catch(() => {})
        )
      );
    })
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'CLEAR_CACHES') {
    event.waitUntil(
      caches.keys().then((keys) => {
        return Promise.all(keys.map((key) => caches.delete(key)));
      })
    );
  }
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);

  if (request.method !== 'GET' || url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/api/') ||
      url.pathname.startsWith('/media/') ||
      url.pathname.startsWith('/static/wallpapers/') ||
      url.pathname.startsWith('/static/live_wallpapers/') ||
      url.pathname.startsWith('/static/videos/')) {
    return;
  }

  // Do not cache UA-switched HTML root shell across desktop/mobile clients
  if (request.mode === 'navigate' || url.pathname === '/' || url.pathname === '/mobile' || url.pathname === '/m') {
    return;
  }

  // Network-first (bypassing stale HTTP disk cache) with Cache fallback for offline use
  event.respondWith(
    fetch(request, { cache: 'no-cache' })
      .then((response) => {
        if (response && response.status === 200 && response.type === 'basic') {
          const clone = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
        }
        return response;
      })
      .catch(() => caches.match(request, { ignoreSearch: true }))
  );
});
