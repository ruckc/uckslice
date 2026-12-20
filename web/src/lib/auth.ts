/** Session handling for the cookie-authenticated API (see docs/auth.md).
 *  - every same-origin /api request carries X-Requested-With (the server's CSRF check)
 *  - a 401 from /api or /auth/me sends the browser to /auth/login?next=<where it was> */
export type AuthUser = {
	provider: string;
	sub: string;
	email: string | null;
	name: string | null;
	picture: string | null;
};

const CSRF = { 'X-Requested-With': 'uckslice' };
let redirecting = false;

export function loginUrl(next = location.pathname + location.search): string {
	return `/auth/login?next=${encodeURIComponent(next)}`;
}

const guarded = (path: string) =>
	(path.startsWith('/api/') && path !== '/api/health') ||
	path === '/auth/me' ||
	path === '/auth/logout';

export function installAuthFetch(): void {
	const orig = window.fetch.bind(window);
	window.fetch = async (input, init) => {
		const url = new URL(input instanceof Request ? input.url : String(input), location.href);
		if (url.origin !== location.origin || !guarded(url.pathname)) return orig(input, init);
		const headers = new Headers(
			init?.headers ?? (input instanceof Request ? input.headers : undefined)
		);
		for (const [k, v] of Object.entries(CSRF)) if (!headers.has(k)) headers.set(k, v);
		const res = await orig(input, { ...init, headers, credentials: 'same-origin' });
		if (res.status === 401 && url.pathname !== '/auth/logout' && !redirecting) {
			redirecting = true;
			location.assign(loginUrl());
		}
		return res;
	};
}

export async function me(): Promise<AuthUser | null> {
	try {
		const res = await fetch('/auth/me');
		if (!res.ok) return null;
		return ((await res.json()) as { user: AuthUser | null }).user;
	} catch {
		return null;
	}
}

export async function logout(): Promise<void> {
	try {
		await fetch('/auth/logout', { method: 'POST' });
	} finally {
		location.assign('/auth/login');
	}
}
