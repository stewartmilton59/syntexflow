const OFFLINE_RESPONSE = new Response(
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Offline</title><body><main><h1>You are offline</h1><p>Reconnect to the internet and try again.</p></main></body></html>',
    {
        headers: { 'Content-Type': 'text/html; charset=utf-8' },
        status: 503,
        statusText: 'Service Unavailable',
    }
);

self.addEventListener('install', function(event) {
    event.waitUntil(self.skipWaiting());
});

self.addEventListener('activate', function(event) {
    event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', function(event) {
    if (event.request.method !== 'GET' || event.request.mode !== 'navigate') return;

    event.respondWith(
        fetch(event.request).catch(function() {
            return OFFLINE_RESPONSE.clone();
        })
    );
});
