/** Calibration benchmarks (GET/POST /api/benchmarks*; see docs/calibration.md). */
import { json, req } from './catalog';
import type { ApiJob } from './jobs';

export type BenchmarkParam = {
	key: string;
	label: string;
	unit: string;
	min: number;
	max: number;
	step: number;
};
export type Benchmark = {
	key: string;
	name: string;
	unit: string;
	summary: string;
	how_to_read: string;
	note: string | null;
	params: BenchmarkParam[];
	defaults: Record<string, number>;
	/** the benchmark's one catalog model: open it in the slicer */
	model_id: number | null;
	/** false: always at the bed's center, not turned (the first layer spans the bed) */
	movable: boolean;
};
export type Section = { label: string; value: number | null; where: string };
/** What a slice job records about its calibration run. */
export type BenchmarkRun = {
	key: string;
	params: Record<string, number>;
	unit: string;
	sections: Section[];
};
export type RunView = {
	print_id: number;
	job_id: number;
	model_id: number;
	at: string;
	outcome: string;
	verdict: 'success' | 'failure' | null;
	pick: number | null;
	pick_label: string | null;
	notes: string | null;
	params: Record<string, number>;
};
export type CalibrationResult = {
	printer: string;
	nozzle: string;
	filament: string;
	benchmark: string;
	unit: string;
	prints: number;
	last: RunView;
	result: RunView | null;
};

export const benchmarksApi = {
	list: (printer: string, nozzle: string, filament: string) =>
		req<Benchmark[]>(
			`/benchmarks/${[printer, nozzle, filament].map(encodeURIComponent).join('/')}`
		),
	run: (
		key: string,
		body: {
			printer: string;
			nozzle: string;
			filament: string;
			params: Record<string, number>;
			/** where the plate put it (footprint center, mm) and its turn about Z; default the bed's center */
			placement?: { x: number; y: number; rot_z: number };
		}
	) => req<ApiJob>(`/benchmarks/${key}/jobs`, json('POST', body)),
	/** The mesh a run with these parameters would slice for this printer (STL, centered on the origin). */
	async preview(
		key: string,
		body: { printer: string; nozzle: string; filament: string; params: Record<string, number> }
	): Promise<File> {
		const res = await fetch(`/api/benchmarks/${key}/preview`, json('POST', body));
		if (!res.ok) {
			let detail = `${res.status} ${res.statusText}`;
			try {
				const b = await res.json();
				if (typeof b?.detail === 'string') detail = b.detail;
			} catch {
				/* keep status text */
			}
			throw new Error(detail);
		}
		const name = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') ?? '')?.[1];
		return new File([await res.blob()], name ?? `${key}.stl`, { type: 'model/stl' });
	},
	results: () => req<CalibrationResult[]>('/benchmarks/results')
};

/** Values that can be picked as the best section (benchmarks with a sweep). */
export const pickable = (run: BenchmarkRun | null | undefined) =>
	(run?.sections ?? []).filter((s) => s.value !== null);

export const BENCH_NAMES: Record<string, string> = {
	first_layer: 'First layer',
	temp_tower: 'Temperature tower',
	flow: 'Flow rate',
	pressure_advance: 'Pressure advance',
	retraction: 'Retraction',
	cube: '20 mm cube',
	tolerance: 'Fit tolerance',
	benchy: '#3DBenchy'
};
