/** Thin typed client for the uckslice backend (/api). Falls back to mock data when the backend is unreachable. */

export type Bed = { x: number; y: number; z: number };
export type Printer = {
	id: string;
	name: string;
	bed?: Bed;
	nozzles: number[];
	filaments: string[];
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

async function call<T>(path: string, fallback: () => T, init?: RequestInit): Promise<Result<T>> {
	try {
		const res = await fetch(`/api${path}`, init);
		const ct = res.headers.get('content-type') ?? '';
		if (!res.ok || !ct.includes('json')) throw new Error(`HTTP ${res.status}`);
		return { data: (await res.json()) as T, source: 'api' };
	} catch {
		return { data: fallback(), source: 'mock' };
	}
}

export const api = {
	printers: () => call('/printers', () => mock.printers),
	profiles: () => call('/profiles', () => mock.profiles),
	jobs: () => call('/jobs', () => [...mock.jobs]),
	/** Multipart: `model` file plus `options` JSON. */
	createJob(model: File, options: JobOptions) {
		const body = new FormData();
		body.append('model', model);
		body.append('options', JSON.stringify(options));
		return call<Job>(
			'/jobs',
			() => {
				const job: Job = {
					id: `j${mock.jobs.length + 1}`,
					model: model.name,
					...options,
					status: 'queued',
					createdAt: new Date().toISOString()
				};
				mock.jobs.unshift(job);
				return job;
			},
			{ method: 'POST', body }
		);
	},
	/** Uploads and selects the file on OctoPrint. Never starts the print. */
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
