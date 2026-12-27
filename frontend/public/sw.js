const CACHE='sf-public-v6';
const SHELL=['/offline.html','/offline.js','/offline.css','/offline-store.js','/manifest.webmanifest','/icon.svg','/icon-192.png','/icon-512.png'];
const AUTH_PATHS=new Set(['/reset-password','/verify-email','/forgot-password','/join','/register']);
const NAVIGATION_TIMEOUT_MS = 2500;
const UNAVAILABLE_STATUSES = new Set([502, 503, 504]);

async function offlinePage() {
 const cache = await caches.open(CACHE);
 return (await cache.match('/offline.html')) ?? new Response('Offline', {status: 503});
}

async function staleWhileRevalidateShell(request, event) {
 const cache = await caches.open(CACHE);
 const cached = await cache.match(request, {ignoreSearch: true});
 const refresh = fetch(request)
  .then(async response => {
   if (response.ok) await cache.put(new URL(request.url).pathname, response.clone());
   return response;
  })
  .catch(() => null);
 if (cached) {
  if (event && typeof event.waitUntil === 'function') event.waitUntil(refresh);
  return cached;
 }
 return (await refresh) ?? new Response('Offline', {status: 503});
}

async function navigate(request, event) {
 const pathname = new URL(request.url).pathname;
 if (pathname === '/offline.html') return staleWhileRevalidateShell(request, event);
 // Never hijack auth token recovery/onboarding links to /offline.html on slow networks.
 if (AUTH_PATHS.has(pathname)) return fetch(request);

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
  event.respondWith(navigate(request, event));return;
 }
 if(SHELL.includes(url.pathname)){
  event.respondWith(staleWhileRevalidateShell(request, event));return;
 }
 if(url.pathname.startsWith('/_next/static/')){
  event.respondWith((async()=>{const cached=await caches.match(request);if(cached)return cached;try{const response=await fetch(request);if(response.ok){const cache=await caches.open(CACHE);await cache.put(request,response.clone());}return response;}catch{return new Response('Offline', {status: 503});}})());
 }
});
