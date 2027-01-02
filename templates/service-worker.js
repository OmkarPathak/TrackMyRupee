{% load static %}// Updated: 2027-01-02 (the theme fades on wide screens)
// Previously updated: 2027-01-02 (the wallet drawings, one of them on the offline page)
// Previously updated: 2026-12-31 (the colour themes)
// Previously updated: 2026-12-30 (the More menu, and the theme button's transition)
// Previously updated: 2026-12-30 (new content takes a touch at once)
// Previously updated: 2026-12-29 (the phone screen's title bar and full-screen forms, the notifications drawer, Select)
// Previously updated: 2026-12-28 (search boxes keep the cursor)
// Previously updated: 2026-12-24 (phone loading placeholders)
// Previously updated: 2026-12-24 (the small icon font)
// Previously updated: 2026-12-23 (precache the version of app_base.js that pages load)
// Previously updated: 2026-12-23 (the daily reminder can be answered from the notification)
// Previously updated: 2026-12-18 (one icon include for every page)
// Previously updated: 2026-10-10 (navigation preload; precache only what pages actually request, never the dashboard HTML)
const CACHE_NAME = 'finance-tracker-v100';
const OFFLINE_URL = '/offline/';

// Precache the offline page and the content-hashed assets every page needs. The pages reference these
// exact (hashed) URLs, so a repeat launch is served from the cache with no network round trip.
// Never precache '/' : it is the signed-in dashboard (one of the heaviest renders, and per-user data
// must not sit in Cache Storage). Navigations always go to the network.
const ASSETS_TO_CACHE = [
  OFFLINE_URL,
  '{% static "style.css" %}',
  '{% static "css/tmr_filter.css" %}',
  '{% static "js/tmr_filter.js" %}',
  '{% static "icon.svg" %}',
  '{% static "img/logo.svg" %}',
  '{% static "vendor/bootstrap/bootstrap.purged.min.css" %}',
  '{% static "js/app_base.js" %}?v=3.1',
  '{% static "vendor/fonts.css" %}',
  '{% static "vendor/bootstrap-icons/bootstrap-icons.min.css" %}',
  '{% static "vendor/bootstrap-icons/fonts/bootstrap-icons-app.woff2" %}',
  '{% static "vendor/chartjs/chart-4.4.7.umd.js" %}',
  '{% static "vendor/bootstrap/bootstrap.bundle.min.js" %}',
  '{% static "vendor/htmx/htmx-2.0.4.min.js" %}',
  '{% static "vendor/alpine/alpine-3.14.9.min.js" %}'
];

// Listen for message from client (SKIP_WAITING)
self.addEventListener('message', (event) => {
  if (event.data && (event.data.type === 'SKIP_WAITING' || event.data === 'skipWaiting')) {
    self.skipWaiting();
  }
});

// Install Event
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      // One 404 must not abort the whole install (addAll is all-or-nothing)
      return Promise.all(ASSETS_TO_CACHE.map((url) => cache.add(url).catch(() => null)));
    })
  );
  self.skipWaiting();
});

// Activate Event - Purge outdated caches immediately
self.addEventListener('activate', (event) => {
  event.waitUntil(Promise.all([
    // Start the page request in parallel with service worker boot (a cold PWA launch otherwise
    // waits for the worker to start before the network request even begins).
    self.registration.navigationPreload ? self.registration.navigationPreload.enable() : Promise.resolve(),
    caches.keys().then((keyList) => {
      return Promise.all(
        keyList.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    })
  ]));
  self.clients.claim();
});

// Fetch Event
self.addEventListener('fetch', (event) => {
  // Only handle standard HTTP/HTTPS GET requests
  if (event.request.method !== 'GET' || !event.request.url.startsWith('http')) {
    return;
  }

  // Ignore Razorpay, manifest, and admin pages
  if (event.request.url.includes('razorpay') || 
      event.request.url.includes('manifest.json') ||
      event.request.url.includes('/tmr_admin/')) {
    return; 
  }

  // Don't cache pricing page
  if (event.request.url.includes('/pricing/')) return;

  const url = new URL(event.request.url);
  const isSameOrigin = url.origin === self.location.origin;

  // Navigation requests (HTML pages) - Network only with offline fallback.
  // Use the preloaded response when the browser already started the request.
  if (event.request.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const preloaded = await event.preloadResponse;
        if (preloaded) return preloaded;
        return await fetch(event.request);
      } catch (err) {
        return caches.match(OFFLINE_URL);
      }
    })());
    return;
  }

  // Static assets on same origin (/static/).
  // Content-hashed files (WhiteNoise manifest: name.<12 hex>.ext) can never change under the same URL,
  // so serve them cache-first and skip the network round trip entirely on repeat visits.
  // Anything else (dev server, un-hashed URLs) stays network-first so edits show up immediately.
  if (isSameOrigin && url.pathname.startsWith('/static/')) {
    const isHashed = /\.[0-9a-f]{12}\.[a-z0-9]+$/i.test(url.pathname);
    const fetchAndStore = () => fetch(event.request).then((response) => {
      if (response && response.status === 200 && response.type === 'basic') {
        const responseClone = response.clone();
        caches.open(CACHE_NAME).then((cache) => {
          cache.put(event.request, responseClone);
        });
      }
      return response;
    });
    if (isHashed) {
      event.respondWith(
        caches.match(event.request, { ignoreSearch: true }).then((cached) => cached || fetchAndStore())
      );
    } else {
      event.respondWith(fetchAndStore().catch(() => caches.match(event.request)));
    }
    return;
  }

  // Explicitly cached CDN assets (Bootstrap, Chart.js, jsdelivr): Cache first, network fallback
  const isCachedCdnAsset = ASSETS_TO_CACHE.some(cachedUrl => {
    return cachedUrl.startsWith('http') && event.request.url.startsWith(cachedUrl.split('?')[0]);
  }) || url.hostname.includes('jsdelivr.net');

  if (isCachedCdnAsset) {
    event.respondWith(
      caches.match(event.request).then((response) => {
        return response || fetch(event.request).then((networkResp) => {
          if (networkResp && networkResp.status === 200) {
            const respClone = networkResp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, respClone));
          }
          return networkResp;
        }).catch(() => null);
      })
    );
    return;
  }

  // All other requests (e.g. Speech Recognition APIs, external services, dynamic endpoints):
  // Let browser handle natively without Service Worker interception
});

// Push Notification Event
self.addEventListener('push', function (event) {
    let payload = {};
    if (event.data) {
        try {
            payload = event.data.json();
        } catch (e) {
            payload = { head: 'TrackMyRupee', body: event.data.text() };
        }
    }
    if (!payload || typeof payload !== 'object') {
        payload = { body: String(payload) };
    }

    event.waitUntil(showPayload(payload));
});

function showPayload(payload) {
    // Browsers require every push to show a notification; an empty one gets the subscription throttled.
    const title = payload.head || 'TrackMyRupee Notification';
    const options = {
        body: payload.body,
        icon: payload.icon || '/static/img/pwa-icon-512.png',
        badge: '/static/img/pwa-icon-512.png',
        image: payload.image || undefined,
        vibrate: [100, 50, 100],
        data: {
            url: payload.url || '/',
            icon: payload.icon,
            alert: payload.alert,              // how to answer an alert from the notification itself
            dayCheck: payload.day_check,       // how to answer "How was today?" from the notification itself
            dateOfArrival: Date.now(),
            primaryKey: 1
        }
    };
    if (payload.tag) options.tag = payload.tag;                // an answer takes the place of the question
    if (payload.actions) options.actions = payload.actions;    // (iPhone shows no buttons: a tap opens the check-in)
    return self.registration.showNotification(title, options);
}

// "Spent nothing" and "Undo" on the daily reminder: saved without opening the app. The signed token in the reminder says who
// and which day; the reply is the notification to show next. When it cannot be saved, say so, and lead to the app.
function answerDayCheck(data, on) {
    return answer(data, data.dayCheck, { on: on });
}

// The same for the buttons on an alert: "Yes, record it" for an EMI, and "Tomorrow".
function answer(data, about, choice) {
    return fetch(resolveNotificationTarget(about.answer_url), {
        method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.assign({ token: about.token }, choice))
    }).then(function (response) {
        if (!response.ok) throw new Error('answer ' + response.status);
        return response.json();
    }).then(function (reply) {
        return showPayload(Object.assign({ icon: data.icon }, reply.notification));
    }).catch(function () {
        return showPayload(Object.assign({ icon: data.icon, url: data.url }, about.failed));
    });
}

// Only same-origin targets are followed; anything else falls back to the home page.
function resolveNotificationTarget(rawUrl) {
    try {
        const target = new URL(rawUrl || '/', self.location.origin);
        if (target.origin === self.location.origin) return target.href;
    } catch (e) {
        // fall through
    }
    return new URL('/', self.location.origin).href;
}

// Notification Click Event
self.addEventListener('notificationclick', function(event) {
    event.notification.close();
    const data = event.notification.data || {};
    if (data.dayCheck && (event.action === 'nothing' || event.action === 'undo')) {
        event.waitUntil(answerDayCheck(data, event.action === 'nothing'));
        return;
    }
    if (data.alert && (event.action === 'record' || event.action === 'tomorrow')) {
        event.waitUntil(answer(data, data.alert, { do: event.action }));
        return;
    }
    const targetUrl = resolveNotificationTarget(data.dayCheck && event.action === 'add' ? data.dayCheck.add_url : data.url);
    event.waitUntil(
        clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function(clientList) {
            // Reuse a window already showing this page; otherwise navigate an open window (or open one)
            for (const client of clientList) {
                if (client.url === targetUrl && 'focus' in client) {
                    return client.focus();
                }
            }
            for (const client of clientList) {
                if ('navigate' in client && 'focus' in client) {
                    return client.focus().then(function (focused) {
                        return (focused || client).navigate(targetUrl);
                    }).catch(function () {
                        return clients.openWindow(targetUrl);
                    });
                }
            }
            return clients.openWindow(targetUrl);
        })
    );
});
