import type { BenchmarkRun } from './benchmarks';
/** Model catalog API: models in folders and tags, their G-code versions and the print log. */

export type Stats = {
	prints: number;
	successes: number;
	failures: number;
	unjudged: number;
	last_printed: string | null;
};
export type FolderNode = {
	id: number;
	name: string;
	parent_id: number | null;
	models: number;
	/** managed by uckslice (Calibration): no rename, move, delete, subfolders or models moved in or out */
	locked: boolean;
	children: FolderNode[];
};
export type Model = {
	id: number;
	name: string;
	filename: string;
	sha256: string;
	size_bytes: number;
	folder_id: number | null;
	folder_path: { id: number; name: string }[];
	notes: string | null;
	tags: string[];
	versions: number;
	stats: Stats;
	/** set for calibration benchmark models (the Calibration folder) */
	benchmark: string | null;
	/** mesh: a 3D model to slice; vector (SVG) or raster (PNG/JPEG): a laser design */
	kind: 'mesh' | 'vector' | 'raster' | 'cnc';
	created_by: string | null;
	created_at: string;
	updated_at: string;
};
export type Version = {
	job_id: number;
	status: string;
	created_at: string;
	finished_at: string | null;
	printer: string;
	nozzle: string;
	filament: string;
	brick_layers: boolean;
	derived_profile: string | null;
	overrides: Record<string, unknown>;
	slicer_version: string | null;
	engine_image: string | null;
	settings_sha256: string | null;
	gcode_sha256: string | null;
	gcode: {
		estimated_time?: string;
		filament_used_g?: string;
		layer_count?: string;
		size_bytes?: number;
	};
	send_status: string | null;
	stats: Stats;
	/** set when this version is a calibration run */
	benchmark: BenchmarkRun | null;
};
export type Outcome = 'printing' | 'completed' | 'failed' | 'cancelled';
export type Verdict = 'success' | 'failure';
export type Print = {
	id: number;
	model_id: number;
	job_id: number | null;
	printer: string;
	uckprint_job_id: string | null;
	outcome: Outcome;
	verdict: Verdict | null;
	/** benchmark prints: the value of the best section */
	pick: number | null;
	notes: string | null;
	end_reason: string | null;
	source: 'uckprint' | 'manual';
	started_at: string | null;
	ended_at: string | null;
	logged_by: string | null;
	created_at: string;
};
export type ModelDetail = Model & { gcode_versions: Version[]; prints: Print[] };
export type ModelQuery = {
	folderId?: number | null;
	recursive?: boolean;
	unfiled?: boolean;
	tags?: string[];
	q?: string;
};

export async function req<T>(url: string, init?: RequestInit): Promise<T> {
	const res = await fetch(`/api${url}`, init);
	if (!res.ok) {
		let detail = `${res.status} ${res.statusText}`;
		try {
			const body = await res.json();
			if (body?.detail)
				detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
		} catch {
			/* keep status text */
		}
		throw new Error(detail);
	}
	return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

export const json = (method: string, body: unknown): RequestInit => ({
	method,
	headers: { 'content-type': 'application/json' },
	body: JSON.stringify(body)
});

export const catalogApi = {
	folders: () => req<{ folders: FolderNode[]; unfiled: number; total: number }>('/folders'),
	createFolder: (name: string, parentId: number | null) =>
		req<FolderNode>('/folders', json('POST', { name, parent_id: parentId })),
	renameFolder: (id: number, name: string) =>
		req<FolderNode>(`/folders/${id}`, json('PATCH', { name })),
	moveFolder: (id: number, parentId: number | null) =>
		req<FolderNode>(`/folders/${id}`, json('PATCH', { parent_id: parentId, move: true })),
	deleteFolder: (id: number) => req<void>(`/folders/${id}`, { method: 'DELETE' }),
	tags: () => req<{ tag: string; models: number }[]>('/tags'),
	models(q: ModelQuery = {}) {
		const p = new URLSearchParams();
		if (q.unfiled) p.set('unfiled', 'true');
		else if (q.folderId != null) {
			p.set('folder_id', String(q.folderId));
			if (q.recursive) p.set('recursive', 'true');
		}
		for (const t of q.tags ?? []) p.append('tag', t);
		if (q.q) p.set('q', q.q);
		return req<Model[]>(`/models?${p}`);
	},
	model: (id: number | string) => req<ModelDetail>(`/models/${id}`),
	upload(file: File, folderId: number | null, tags: string[] = []) {
		const body = new FormData();
		body.append('file', file);
		if (folderId != null) body.append('folder_id', String(folderId));
		if (tags.length) body.append('tags', tags.join(','));
		return req<Model & { created: boolean }>('/models', { method: 'POST', body });
	},
	update: (
		id: number,
		fields: Partial<{ name: string; folder_id: number | null; tags: string[]; notes: string }>
	) => req<Model>(`/models/${id}`, json('PATCH', fields)),
	remove: (id: number) => req<void>(`/models/${id}`, { method: 'DELETE' }),
	fileUrl: (id: number) => `/api/models/${id}/file`,
	/** The model as a mesh the 3D view can draw: STL/3MF/OBJ as they are, STEP and AMF converted to STL by the API. */
	async mesh(m: Pick<Model, 'id' | 'filename'>): Promise<File> {
		const res = await fetch(`/api/models/${m.id}/mesh`);
		if (!res.ok) {
			const detail = await res
				.json()
				.then((j) => j.detail)
				.catch(() => null);
			throw new Error(detail ?? `model mesh: HTTP ${res.status}`);
		}
		const converted = /\.(step|stp|amf)$/i.test(m.filename);
		const name = converted ? m.filename.replace(/\.[^.]+$/, '.stl') : m.filename;
		return new File([await res.blob()], name);
	},
	async file(m: Pick<Model, 'id' | 'filename'>): Promise<File> {
		const res = await fetch(catalogApi.fileUrl(m.id));
		if (!res.ok) throw new Error(`model file: HTTP ${res.status}`);
		return new File([await res.blob()], m.filename);
	},
	judge: (
		printId: number,
		fields: Partial<{
			verdict: Verdict | null;
			notes: string;
			outcome: Outcome;
			pick: number | null;
		}>
	) => req<Print>(`/prints/${printId}`, json('PATCH', fields)),
	logPrint: (
		modelId: number,
		body: {
			printer: string;
			outcome: Exclude<Outcome, 'printing'>;
			verdict?: Verdict | null;
			notes?: string;
			job_id?: number | null;
			printed_at?: string;
		}
	) => req<Print>(`/models/${modelId}/prints`, json('POST', body)),
	deletePrint: (printId: number) => req<void>(`/prints/${printId}`, { method: 'DELETE' })
};

/** Folder tree flattened to "Parent / Child" labels, for selects. */
export function folderOptions(
	nodes: FolderNode[],
	prefix = ''
): { value: number; label: string }[] {
	return nodes.flatMap((n) =>
		n.locked
			? []
			: [
					{ value: n.id, label: prefix + n.name },
					...folderOptions(n.children, `${prefix}${n.name} / `)
				]
	);
}

export const fmtBytes = (n: number) =>
	n > 1 << 20 ? `${(n / (1 << 20)).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} kB`;

/** One-line result of a print for badges: the person's verdict wins over what the machine reported. */
export function printResult(p: Pick<Print, 'outcome' | 'verdict'>): {
	label: string;
	intent: 'success' | 'danger' | 'warning' | 'neutral' | 'primary';
} {
	if (p.verdict === 'success') return { label: 'Success', intent: 'success' };
	if (p.verdict === 'failure') return { label: 'Failure', intent: 'danger' };
	if (p.outcome === 'printing') return { label: 'Printing', intent: 'primary' };
	if (p.outcome === 'failed') return { label: 'Failed', intent: 'danger' };
	if (p.outcome === 'cancelled') return { label: 'Cancelled (not judged)', intent: 'warning' };
	return { label: 'Completed (not judged)', intent: 'neutral' };
}

/** The API renders times as "YYYY-MM-DD HH:MM:SS" in UTC. */
export function fmtTime(t: string | null | undefined): string {
	if (!t) return '–';
	const d = new Date(t.includes('T') ? t : t.replace(' ', 'T') + 'Z');
	return Number.isNaN(d.getTime())
		? t
		: d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}
