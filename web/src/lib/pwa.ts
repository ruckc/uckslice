/** Browser-side PWA / Web Push helpers. Everything feature-detects; nothing throws on plain HTTP. */

export type PushSupport =
	{ ok: true } | { ok: false; reason: 'insecure' | 'unsupported' | 'ios-install'; message: string };

const isIos = () =>
	/iPad|iPhone|iPod/.test(navigator.userAgent) ||
	(navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
export const isStandalone = () =>
	matchMedia('(display-mode: standalone)').matches ||
	(navigator as Navigator & { standalone?: boolean }).standalone === true;

export function pushSupport(): PushSupport {
	if (!window.isSecureContext) {
		return {
			ok: false,
			reason: 'insecure',
			message:
				'Needs HTTPS: service workers and push only work on a secure origin (https:// or localhost). This site is served over plain HTTP.'
		};
	}
	if (isIos() && !isStandalone()) {
		return {
			ok: false,
			reason: 'ios-install',
			message:
				'On iPhone/iPad, add uckslice to the Home Screen (Share, Add to Home Screen) and open it from there to enable notifications.'
		};
	}
	if (
		!('serviceWorker' in navigator) ||
		!('PushManager' in window) ||
		!('Notification' in window)
	) {
		return { ok: false, reason: 'unsupported', message: 'This browser does not support Web Push.' };
	}
	return { ok: true };
}

const b64uToBytes = (s: string) => {
	const pad = '='.repeat((4 - (s.length % 4)) % 4);
	const raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
	return Uint8Array.from(raw, (c) => c.charCodeAt(0));
};

async function json<T>(path: string, init?: RequestInit): Promise<T> {
	const res = await fetch(`/api/push${path}`, init);
	if (!res.ok) {
		let d = `HTTP ${res.status}`;
		try {
			const b = await res.json();
			if (typeof b.detail === 'string') d = b.detail;
		} catch {
			/* keep status */
		}
		throw new Error(d);
	}
	return res.status === 204 ? (undefined as T) : res.json();
}
const post = (path: string, body: unknown, method = 'POST') =>
	json(path, {
		method,
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(body)
	});

export type Prefs = Record<string, boolean>;
export type EventInfo = { key: string; label: string };

export const pushApi = {
	events: () => json<EventInfo[]>('/events'),
	status: (endpoint: string) =>
		post('/status', { endpoint }) as Promise<{ subscribed: boolean; prefs: Prefs | null }>,
	setPrefs: (endpoint: string, prefs: Prefs) => post('/prefs', { endpoint, prefs }, 'PUT'),
	test: (endpoint: string) => post('/test', { endpoint }),
	unsubscribeServer: (endpoint: string) => post('/unsubscribe', { endpoint })
};

export async function registration() {
	return navigator.serviceWorker.ready;
}

export async function currentSubscription(): Promise<PushSubscription | null> {
	if (!pushSupport().ok) return null;
	return (await registration()).pushManager.getSubscription();
}

export async function subscribe(): Promise<PushSubscription> {
	const perm = await Notification.requestPermission();
	if (perm !== 'granted') throw new Error('Notification permission was not granted');
	const { public_key } = await json<{ public_key: string }>('/vapid-public-key');
	const reg = await registration();
	const sub = await reg.pushManager.subscribe({
		userVisibleOnly: true,
		applicationServerKey: b64uToBytes(public_key) as BufferSource
	});
	await post('/subscribe', { subscription: sub.toJSON() });
	return sub;
}

export async function unsubscribe(): Promise<void> {
	const sub = await currentSubscription();
	if (!sub) return;
	await pushApi.unsubscribeServer(sub.endpoint).catch(() => {});
	await sub.unsubscribe();
}

// --- install prompt ---
type InstallEvent = Event & { prompt(): Promise<void> };
let deferred: InstallEvent | null = null;
const listeners = new Set<() => void>();
export function initInstallPrompt() {
	window.addEventListener('beforeinstallprompt', (e) => {
		e.preventDefault();
		deferred = e as InstallEvent;
		listeners.forEach((l) => l());
	});
	window.addEventListener('appinstalled', () => {
		deferred = null;
		listeners.forEach((l) => l());
	});
}
export const canInstall = () => deferred !== null;
export const onInstallChange = (fn: () => void) => {
	listeners.add(fn);
	return () => listeners.delete(fn);
};
export async function promptInstall() {
	const d = deferred;
	if (!d) return;
	deferred = null;
	await d.prompt();
	listeners.forEach((l) => l());
}
