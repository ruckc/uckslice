/// <reference types="@sveltejs/kit" />
/// <reference lib="webworker" />
import { immutable, assets } from '$app/manifest';
import { version } from '$app/env';

const build = immutable.map((e) => e.path as string);
const files = assets.map((e) => e.path as string);

const sw = self as unknown as ServiceWorkerGlobalScope;
const SHELL = `shell-${version}`;
// Authenticated API responses (and anything under /auth, /mcp, OAuth endpoints) are NEVER cached or intercepted:
// the cache is shared by every user of this browser profile and outlives logout.
const PASSTHROUGH = /^\/(api|auth|mcp|authorize|token|register|revoke|\.well-known)(\/|$)/;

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
			.then((keys) => Promise.all(keys.filter((k) => k !== SHELL).map((k) => caches.delete(k))))
			.then(() => sw.clients.claim())
	);
});

sw.addEventListener('fetch', (event) => {
	const req = event.request;
	if (req.method !== 'GET') return;
	const url = new URL(req.url);
	if (url.origin !== sw.location.origin) return;

	if (PASSTHROUGH.test(url.pathname)) return; // network only, untouched
	// OctoPrint lives behind the same proxy at other prefixes (/ender5, /a350): never intercept those.
	if (req.mode === 'navigate' && /^\/(jobs|profiles|settings)?(\/|$)/.test(url.pathname)) {
		event.respondWith(fetch(req).catch(async () => (await caches.match('/')) ?? Response.error()));
		return;
	}
	if (build.includes(url.pathname) || files.includes(url.pathname)) {
		event.respondWith(caches.match(req).then((hit) => hit ?? fetch(req)));
	}
});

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
