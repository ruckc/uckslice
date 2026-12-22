/** Laser jobs (GET /api/laser/presets, POST /api/laser/preview, POST /api/laser/jobs; see docs/laser.md). */
import { json, req } from './catalog';
import type { ApiJob } from './jobs';

export type LaserMode = 'vector' | 'raster';
export type LaserPreset = {
	id: string;
	name: string;
	laser_w: number;
	mode: LaserMode;
	power_pct: number;
	speed: number;
	passes: number;
	line_interval?: number;
	levels?: number;
};
export type Anchor = 'center' | 'bottom-left';
export type LaserSettings = {
	model_id: number;
	printer: string;
	preset?: string | null;
	power_pct?: number | null;
	speed?: number | null;
	passes?: number | null;
	line_interval?: number | null;
	levels?: number | null;
	anchor?: Anchor;
	rot_z?: number;
	scale?: number;
	width_mm?: number | null;
};
/** A burn: from (x0, y0) to (x1, y1) at power 0-1, in mm from the work origin. */
export type Segment = [number, number, number, number, number];
export type LaserPreview = {
	mode: LaserMode;
	bounds: [number, number, number, number] | null;
	size_mm: [number, number];
	burn_mm: number;
	travel_mm: number;
	estimated_s: number;
	segments: Segment[];
	truncated: boolean;
	area: [number, number];
	params: Record<string, number | null>;
};
/** What a laser job records (jobs.laser). */
export type LaserRun = {
	mode: LaserMode;
	preset: { id: string; name: string } | null;
	laser_w: number | null;
	params: {
		power_pct: number;
		speed: number;
		passes: number;
		line_interval: number;
		levels: number;
	};
	anchor: Anchor;
	rot_z?: number;
	scale?: number;
	width_mm?: number;
	summary: { size_mm: [number, number]; burn_mm: number; estimated_s: number };
};

/** Drop unset values so the preset's apply. */
const clean = (s: LaserSettings) =>
	Object.fromEntries(
		Object.entries(s).filter(([, v]) => v !== null && v !== undefined && v !== '')
	);

export const laserApi = {
	presets: () => req<{ status: string | null; presets: LaserPreset[] }>('/laser/presets'),
	preview: (s: LaserSettings) => req<LaserPreview>('/laser/preview', json('POST', clean(s))),
	create: (s: LaserSettings) => req<ApiJob>('/laser/jobs', json('POST', clean(s)))
};

/** Burn segments of uckslice laser G-code (M3 S on, M5 off, G0/G1 moves), for drawing a job's toolpath. */
export function gcodeSegments(gcode: string, max = 40000): Segment[] {
	let x = 0,
		y = 0,
		s = 0;
	const out: Segment[] = [];
	for (const line of gcode.split('\n')) {
		if (!line || line[0] === ';') continue;
		const cmd = line.split(' ', 1)[0];
		const word = (k: string) => {
			const m = new RegExp(`\\b${k}(-?[\\d.]+)`).exec(line);
			return m ? Number(m[1]) : null;
		};
		if (cmd === 'M3') s = word('S') ?? 255;
		else if (cmd === 'M5') s = 0;
		else if (cmd === 'G0' || cmd === 'G1') {
			const nx = word('X') ?? x;
			const ny = word('Y') ?? y;
			if (cmd === 'G1' && s > 0 && (nx !== x || ny !== y) && out.length < max)
				out.push([x, y, nx, ny, s / 255]);
			x = nx;
			y = ny;
		}
	}
	return out;
}

export function fmtDuration(s: number): string {
	const h = Math.floor(s / 3600);
	const m = Math.floor((s % 3600) / 60);
	return h ? `${h} h ${m} min` : m ? `${m} min ${Math.round(s % 60)} s` : `${Math.round(s)} s`;
}
