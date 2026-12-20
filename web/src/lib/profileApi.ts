/** Typed client for the profile editor endpoints (issue #11). Falls back to a tiny mock when the backend is unreachable. */

export type Fragment = { id: string; kind: string; modified: boolean };
export type FragmentDoc = {
	id: string;
	content: Record<string, unknown>;
	default: Record<string, unknown>;
	modified: boolean;
	warnings?: string[];
};
export type Composed = {
	ok: boolean;
	errors: string[];
	warnings: string[];
	machine?: Record<string, unknown>;
	process?: Record<string, unknown>;
	filament?: Record<string, unknown>;
	status?: Record<'machine' | 'process' | 'filament', string | null | undefined>;
};
export type Combo = { printer: string; nozzle: string; filament: string; brick: boolean };
export type SaveResult = { ok: true; doc: FragmentDoc } | { ok: false; errors: string[] };

const MOCK_FRAGS: Record<string, Record<string, unknown>> = {
	'base/process': { type: 'process', layer_height: '0.2', wall_loops: '3' },
	'printers/ender5/machine': { type: 'machine', _status: 'unverified', printable_height: '300' },
	'nozzles/0.4/process': { type: 'process', layer_height: '0.2', line_width: '0.42' },
	'nozzles/0.6/process': { type: 'process', _status: 'untested', layer_height: '0.3' },
	'filaments/pla': { type: 'filament', nozzle_temperature: ['210'] },
	'overlays/brick_layers': { type: 'process', staggered_perimeters: '1' }
};
const mockEdits: Record<string, Record<string, unknown>> = {};
const mockDoc = (id: string): FragmentDoc => ({
	id,
	content: mockEdits[id] ?? MOCK_FRAGS[id] ?? {},
	default: MOCK_FRAGS[id] ?? {},
	modified: id in mockEdits
});

async function http<T>(path: string, init: RequestInit | undefined, fallback: () => T): Promise<T> {
	let res: Response;
	try {
		res = await fetch(`/api${path}`, init);
	} catch {
		return fallback();
	}
	const ct = res.headers.get('content-type') ?? '';
	if (!ct.includes('json')) return fallback();
	const body = await res.json();
	if (!res.ok) {
		const d = body?.detail;
		const errors: string[] = d?.errors?.length ? d.errors : [d?.message ?? `HTTP ${res.status}`];
		throw Object.assign(new Error(errors[0]), { errors });
	}
	return body as T;
}

const json = (method: string, body?: unknown): RequestInit => ({
	method,
	headers: { 'content-type': 'application/json' },
	body: body === undefined ? undefined : JSON.stringify(body)
});

export const profileApi = {
	fragments: () =>
		http<Fragment[]>('/profiles/fragments', undefined, () =>
			Object.keys(MOCK_FRAGS).map((id) => ({
				id,
				kind: id.split('/')[0],
				modified: id in mockEdits
			}))
		),
	fragment: (id: string) =>
		http<FragmentDoc>(`/profiles/fragments/${id}`, undefined, () => mockDoc(id)),
	async save(id: string, content: Record<string, unknown>): Promise<SaveResult> {
		try {
			const doc = await http<FragmentDoc>(
				`/profiles/fragments/${id}`,
				json('PUT', { content }),
				() => {
					mockEdits[id] = content;
					return mockDoc(id);
				}
			);
			return { ok: true, doc };
		} catch (e) {
			return { ok: false, errors: (e as { errors?: string[] }).errors ?? [String(e)] };
		}
	},
	revert: (id: string) =>
		http<FragmentDoc>(`/profiles/fragments/${id}`, { method: 'DELETE' }, () => {
			delete mockEdits[id];
			return mockDoc(id);
		}),
	/** Compose + validate a combo, optionally overlaying an unsaved draft fragment. */
	validate(c: Combo, draft?: { id: string; content: Record<string, unknown> }): Promise<Composed> {
		const q = new URLSearchParams({
			printer: c.printer,
			nozzle: c.nozzle,
			filament: c.filament,
			brick: String(c.brick)
		});
		return http<Composed>(
			`/profiles/validate-compose?${q}`,
			json('POST', { drafts: draft ? { [draft.id]: draft.content } : {} }),
			() => ({
				ok: true,
				errors: [],
				warnings: ['mock data: backend unreachable'],
				process: { ...(draft?.content ?? {}) }
			})
		);
	}
};
