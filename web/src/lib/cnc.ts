import { json, req } from './catalog';
import type { ApiJob } from './jobs';

/** CNC jobs: a finished toolpath (.cnc/.nc) from the catalog, checked by the API and sent to uckprint held. */
export type CncOrigin = 'stock-top-center' | 'stock-top-front-left';
export type Bit = {
	type: 'flat' | 'ball' | 'v';
	diameter_mm: number;
	flutes?: number | null;
	angle_deg?: number | null;
};
export type Stock = { x: number; y: number; z: number };
export type Sequence = { group: string; index: number; count: number; label?: string | null };
/** [x0, y0, z0, x1, y1, z1, cut 0|1] in mm from the work origin (Z0 = stock top) */
export type CncSegment = [number, number, number, number, number, number, number];
type Range = [number, number];
export type CncAnalysis = {
	ok: boolean;
	errors: string[];
	warnings: string[];
	bounds_mm: { x: Range; y: Range; z: Range } | null;
	size_mm: { x: number; y: number; z: number } | null;
	cut_mm: number;
	rapid_mm: number;
	estimated_s: number;
	spindle_pct_max: number;
};
export type CncPreview = CncAnalysis & {
	segments: CncSegment[];
	segments_total: number;
	area: [number, number];
};
export type CncSettings = {
	model_id: number;
	printer: string;
	bit: Bit;
	spindle_rpm: number;
	stock_mm: Stock;
	origin: CncOrigin;
	material: string;
	estimated_time_s?: number | null;
	sequence?: Sequence | null;
};
/** what a CNC job keeps (jobs.cnc) */
export type CncRecord = Omit<CncSettings, 'model_id' | 'printer'> & { analysis: CncAnalysis };

export const cncApi = {
	preview: (b: { model_id: number; printer: string; stock_mm: Stock | null; origin: CncOrigin }) =>
		req<CncPreview>('/cnc/preview', json('POST', b)),
	create: (s: CncSettings) => req<ApiJob & { analysis: CncAnalysis }>('/cnc/jobs', json('POST', s))
};

/** The stock's X/Y rectangle in the job's frame: [x0, y0, x1, y1]. */
export function stockFootprint(origin: CncOrigin, s: Stock): [number, number, number, number] {
	return origin === 'stock-top-center' ? [-s.x / 2, -s.y / 2, s.x / 2, s.y / 2] : [0, 0, s.x, s.y];
}
