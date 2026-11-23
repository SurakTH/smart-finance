const CACHE='sf-public-v4';
const SHELL=['/offline.html','/offline.js','/offline.css','/offline-store.js','/manifest.webmanifest','/icon.svg','/icon-192.png','/icon-512.png'];
const NAVIGATION_TIMEOUT_MS = 2500;
const UNAVAILABLE_STATUSES = new Set([502, 503, 504]);

async function offlinePage() {
 const cache = await caches.open(CACHE);
 return (await cache.match('/offline.html')) ?? new Response('Offline', {status: 503});
}

async function navigate(request) {
 if (new URL(request.url).pathname === '/offline.html') return offlinePage();

 // A phone can have internet access while the private app server is unreachable.
 const controller = new AbortController();
 const timeout = setTimeout(() => controller.abort(), NAVIGATION_TIMEOUT_MS);
 try {
  const response = await fetch(request, {signal: controller.signal});
  if (!UNAVAILABLE_STATUSES.has(response.status)) return response;
 } catch {
  // Network failures and slow connections both use the precached offline page.
 } finally {
  clearTimeout(timeout);
 }
 return offlinePage();
}

self.addEventListener('install',event=>event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(SHELL))));
self.addEventListener('activate',event=>event.waitUntil((async()=>{for(const name of await caches.keys())if(name.startsWith('sf-public-')&&name!==CACHE)await caches.delete(name);await self.clients.claim();})()));
self.addEventListener('message',event=>{if(event.data==='SKIP_WAITING')self.skipWaiting();});
self.addEventListener('fetch',event=>{
 const request=event.request,url=new URL(request.url);
 // Financial APIs, auth, chat images, and POSTs are ALWAYS network-only.
 if(request.method!=='GET'||url.origin!==location.origin||url.pathname.startsWith('/api/'))return;
 if(request.mode==='navigate'){
  event.respondWith(navigate(request));return;
 }
 if(SHELL.includes(url.pathname)||url.pathname.startsWith('/_next/static/')){
  event.respondWith((async()=>{const cached=await caches.match(request);if(cached)return cached;const response=await fetch(request);if(response.ok){const cache=await caches.open(CACHE);await cache.put(request,response.clone());}return response;})());
 }
});
