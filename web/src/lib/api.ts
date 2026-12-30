/** Thin typed client for the uckslice backend (/api). Falls back to mock data when the backend is unreachable. */

export type Bed = { x: number; y: number; z: number };
export type Printer = {
	id: string;
	name: string;
	bed?: Bed;
	nozzles: number[];
	filaments: string[];
	/** what this printer last printed (else last sliced for it): the default filament */
	last_filament?: string | null;
};
export type Profile = {
	id: string;
	name: string;
	printer: string;
	nozzle: number;
	filament: string;
	layerHeight: number;
};
export type JobStatus = 'queued' | 'slicing' | 'done' | 'failed' | 'sent';
export type Job = {
	id: string;
	model: string;
	printer: string;
	nozzle: number;
	filament: string;
	brickLayers: boolean;
	status: JobStatus;
	createdAt: string;
};
export type JobOptions = {
	printer: string;
	nozzle: number;
	filament: string;
	brickLayers: boolean;
	/** Per-job setting overrides (catalog key -> Orca-form value), validated server-side. */
	overrides?: Record<string, string | string[]>;
	/** Id of a derived profile (#23) applied under the overrides. */
	derivedProfile?: string | null;
	/** Catalog model this slice is a version of (the upload may be the plate's re-arranged copy). */
	modelId?: number | null;
	/** the model is the plate's arrangement (bed coordinates): the slicer keeps its position */
	placed?: boolean;
};

const NOZZLES = [0.2, 0.4, 0.6, 0.8];
const FILAMENTS = ['PLA', 'PETG', 'ABS', 'ASA'];

const mock = {
	printers: [
		{
			id: 'ender5',
			name: 'Ender 5',
			bed: { x: 230, y: 225, z: 300 },
			nozzles: NOZZLES,
			filaments: FILAMENTS
		},
		{
			id: 'a350',
			name: 'Snapmaker A350',
			bed: { x: 320, y: 350, z: 325 },
			nozzles: NOZZLES,
			filaments: FILAMENTS
		}
	] as Printer[],
	profiles: [
		{
			id: 'p1',
			name: 'Ender 5 0.4 PLA standard',
			printer: 'ender5',
			nozzle: 0.4,
			filament: 'PLA',
			layerHeight: 0.2
		},
		{
			id: 'p2',
			name: 'Ender 5 0.6 PETG draft',
			printer: 'ender5',
			nozzle: 0.6,
			filament: 'PETG',
			layerHeight: 0.3
		},
		{
			id: 'p3',
			name: 'A350 0.4 ABS standard',
			printer: 'a350',
			nozzle: 0.4,
			filament: 'ABS',
			layerHeight: 0.2
		}
	] as Profile[],
	jobs: [
		{
			id: 'j1',
			model: 'bracket.stl',
			printer: 'ender5',
			nozzle: 0.4,
			filament: 'PLA',
			brickLayers: true,
			status: 'done',
			createdAt: '2026-12-18T14:02:00Z'
		},
		{
			id: 'j2',
			model: 'enclosure.3mf',
			printer: 'a350',
			nozzle: 0.6,
			filament: 'PETG',
			brickLayers: false,
			status: 'sent',
			createdAt: '2026-12-18T09:40:00Z'
		},
		{
			id: 'j3',
			model: 'gear.stl',
			printer: 'ender5',
			nozzle: 0.2,
			filament: 'ABS',
			brickLayers: false,
			status: 'failed',
			createdAt: '2026-12-17T20:15:00Z'
		}
	] as Job[]
};

export type Source = 'api' | 'mock';
export type Result<T> = { data: T; source: Source };

class BackendError extends Error {}

async function call<T>(path: string, fallback: () => T, init?: RequestInit): Promise<Result<T>> {
	try {
		const res = await fetch(`/api${path}`, init);
		const ct = res.headers.get('content-type') ?? '';
		if (!ct.includes('json')) throw new Error(`HTTP ${res.status}`);
		const body = await res.json();
		if (!res.ok) {
			// The backend answered: surface its validation errors instead of silently using mock data.
			const d = body?.detail;
			const msg =
				Array.isArray(d?.errors) && d.errors.length ? d.errors.join('; ') : (d?.message ?? d);
			throw new BackendError(typeof msg === 'string' ? msg : `HTTP ${res.status}`);
		}
		return { data: body as T, source: 'api' };
	} catch (e) {
		if (e instanceof BackendError) throw e;
		return { data: fallback(), source: 'mock' };
	}
}

export const api = {
	printers: () => call('/printers', () => mock.printers),
	profiles: () => call('/profiles', () => mock.profiles),
	jobs: () => call('/jobs', () => [...mock.jobs]),
	/** Multipart form: `model` file plus the job fields (POST /api/jobs). */
	createJob(model: File, options: JobOptions) {
		const body = new FormData();
		body.append('model', model);
		body.append('printer', options.printer);
		body.append('nozzle', String(options.nozzle));
		body.append('filament', options.filament.toLowerCase());
		body.append('brick_layers', String(options.brickLayers));
		if (options.overrides && Object.keys(options.overrides).length)
			body.append('overrides', JSON.stringify(options.overrides));
		if (options.derivedProfile) body.append('derived_profile', options.derivedProfile);
		if (options.modelId != null) body.append('model_id', String(options.modelId));
		if (options.placed) body.append('placed', 'true');
		return call<Job>(
			'/jobs',
			() => {
				const job: Job = {
					id: `j${mock.jobs.length + 1}`,
					model: model.name,
					printer: options.printer,
					nozzle: options.nozzle,
					filament: options.filament,
					brickLayers: options.brickLayers,
					status: 'queued',
					createdAt: new Date().toISOString()
				};
				mock.jobs.unshift(job);
				return job;
			},
			{ method: 'POST', body }
		);
	},
	/** Queues the file on hold in uckprint. Never starts the print. */
	sendJob: (id: string) =>
		call<Job | null>(
			`/jobs/${encodeURIComponent(id)}/send`,
			() => {
				const j = mock.jobs.find((x) => x.id === id);
				if (j) j.status = 'sent';
				return j ?? null;
			},
			{ method: 'POST' }
		)
};
