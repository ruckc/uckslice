/// <reference types="@sveltejs/kit" />
/// <reference lib="webworker" />
import { immutable, assets } from '$app/manifest';
import { version } from '$app/env';

const build = immutable.map((e) => e.path as string);
const files = assets.map((e) => e.path as string);

const sw = self as unknown as ServiceWorkerGlobalScope;
const SHELL = `shell-${version}`;
const API = `api-${version}`;
// Harmless, read-only API GETs that may be served stale when offline. Never job data or G-code.
const CACHEABLE_API = [/^\/api\/printers(\/[^/]+)?$/, /^\/api\/profiles$/, /^\/api\/push\/events$/];

sw.addEventListener('install', (event) => {
	event.waitUntil(
		caches
			.open(SHELL)
			.then((c) => c.addAll([...build, ...files, '/']))
			.then(() => sw.skipWaiting())
	);
});

sw.addEventListener('activate', (event) => {
	event.waitUntil(
		caches
			.keys()
			.then((keys) =>
				Promise.all(keys.filter((k) => k !== SHELL && k !== API).map((k) => caches.delete(k)))
			)
			.then(() => sw.clients.claim())
	);
});

sw.addEventListener('fetch', (event) => {
	const req = event.request;
	if (req.method !== 'GET') return;
	const url = new URL(req.url);
	if (url.origin !== sw.location.origin) return;

	if (url.pathname.startsWith('/api/')) {
		if (!CACHEABLE_API.some((re) => re.test(url.pathname))) return; // network only
		event.respondWith(networkFirst(req));
		return;
	}
	// OctoPrint lives behind the same proxy at other prefixes (/ender5, /a350): never intercept those.
	if (req.mode === 'navigate' && /^\/(jobs|profiles|settings)?(\/|$)/.test(url.pathname)) {
		event.respondWith(fetch(req).catch(async () => (await caches.match('/')) ?? Response.error()));
		return;
	}
	if (build.includes(url.pathname) || files.includes(url.pathname)) {
		event.respondWith(caches.match(req).then((hit) => hit ?? fetch(req)));
	}
});

async function networkFirst(req: Request): Promise<Response> {
	const cache = await caches.open(API);
	try {
		const res = await fetch(req);
		if (res.ok) cache.put(req, res.clone());
		return res;
	} catch {
		const hit = await cache.match(req);
		if (hit) return hit;
		throw new Error('offline');
	}
}

type PushPayload = { title?: string; body?: string; url?: string; tag?: string; event?: string };

sw.addEventListener('push', (event) => {
	let p: PushPayload;
	try {
		p = event.data?.json() ?? {};
	} catch {
		p = { body: event.data?.text() };
	}
	event.waitUntil(
		sw.registration.showNotification(p.title ?? 'uckslice', {
			body: p.body ?? '',
			tag: p.tag,
			icon: '/icons/icon-192.png',
			badge: '/icons/icon-192.png',
			data: { url: p.url ?? '/' }
		})
	);
});

sw.addEventListener('notificationclick', (event) => {
	event.notification.close();
	const url = (event.notification.data as { url?: string } | undefined)?.url ?? '/';
	event.waitUntil(
		sw.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((wins) => {
			for (const w of wins) {
				if ('focus' in w) {
					w.navigate(url).catch(() => {});
					return w.focus();
				}
			}
			return sw.clients.openWindow(url);
		})
	);
});
