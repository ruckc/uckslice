/** Typed client for the settings catalog (#22) and derived profile (#23) endpoints. */
import type { Catalog, Values } from './catalog';

export type Combo = { printer: string; nozzle: string; filament: string; brick?: boolean };
export type Derived = {
	id: string;
	name: string;
	description: string;
	printer: string | null;
	nozzle: string | null;
	filament: string | null;
	brick_layers: boolean;
	parent: string | null;
	overrides: Values;
	created_at?: string;
	updated_at?: string;
	depth?: number | null;
	chain?: string[];
	children?: string[];
	effective_combo?: { printer: string | null; nozzle: string | null; filament: string | null };
	warnings?: string[];
};
export type DiffRow = {
	key: string;
	label: string;
	category?: string;
	group?: string;
	scope?: string;
	from: string | string[] | null;
	to: string | string[];
	changed: boolean;
};
export type Validation = { ok: boolean; errors: string[]; warnings: string[] };

export class ApiError extends Error {
	errors: string[];
	constructor(errors: string[]) {
		super(errors[0] ?? 'request failed');
		this.errors = errors;
	}
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
	const res = await fetch(`/api${path}`, init);
	const ct = res.headers.get('content-type') ?? '';
	if (res.status === 204) return undefined as T;
	if (!ct.includes('json')) throw new ApiError([`backend unreachable (HTTP ${res.status})`]);
	const body = await res.json();
	if (!res.ok) {
		const d = body?.detail;
		const errors: string[] =
			Array.isArray(d?.errors) && d.errors.length
				? d.errors
				: [d?.message ?? (typeof d === 'string' ? d : `HTTP ${res.status}`)];
		throw new ApiError(errors);
	}
	return body as T;
}
const json = (method: string, body?: unknown): RequestInit => ({
	method,
	headers: { 'content-type': 'application/json' },
	body: body === undefined ? undefined : JSON.stringify(body)
});

let catalogP: Promise<Catalog> | null = null;
export const settingsApi = {
	catalog(): Promise<Catalog> {
		catalogP ??= http<Catalog>('/settings/catalog').catch((e) => {
			catalogP = null;
			throw e;
		});
		return catalogP;
	},
	baseline(c: Combo, derived?: string | null): Promise<Values> {
		const q = new URLSearchParams({
			printer: c.printer,
			nozzle: c.nozzle,
			filament: c.filament,
			brick: String(!!c.brick)
		});
		if (derived) q.set('derived_profile', derived);
		return http<{ values: Values }>(`/settings/baseline?${q}`).then((r) => r.values);
	},
	validate(c: Combo, overrides: Values, derived?: string | null): Promise<Validation> {
		return http<Validation>(
			'/settings/validate',
			json('POST', { ...c, overrides, derived_profile: derived ?? null })
		);
	}
};

export const derivedApi = {
	list: () => http<Derived[]>('/derived-profiles'),
	get: (id: string) => http<Derived>(`/derived-profiles/${encodeURIComponent(id)}`),
	create: (body: Partial<Derived> & { name: string }) =>
		http<Derived>('/derived-profiles', json('POST', body)),
	update: (id: string, body: Partial<Derived> & { clear_parent?: boolean }) =>
		http<Derived>(`/derived-profiles/${encodeURIComponent(id)}`, json('PUT', body)),
	clone: (id: string, name: string) =>
		http<Derived>(`/derived-profiles/${encodeURIComponent(id)}/clone`, json('POST', { name })),
	remove: (id: string) =>
		http<void>(`/derived-profiles/${encodeURIComponent(id)}`, { method: 'DELETE' }),
	diff: (id: string) =>
		http<{ id: string; parent: string | null; against: Combo; diff: DiffRow[] }>(
			`/derived-profiles/${encodeURIComponent(id)}/diff`
		)
};
