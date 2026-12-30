import { json, req } from './catalog';
import type { ApiJob } from './jobs';

/** Overprinting: a multi-part 3MF printed colour after colour onto the part still on the bed (docs/overprint.md). */
export type OverprintPart = {
	name: string;
	/** the file's print order (terrainprint: land 1, water 2, roads 3, buildings 4) */
	extruder: number | null;
	/** #rrggbb from the file, when it says */
	colour: string | null;
	triangles: number;
	pieces: number;
	bounds_mm: { min: number[]; max: number[] };
};
export type Colour = { part: string; filament: string };
export type OverprintBody = {
	model_id: number;
	printer: string;
	nozzle: string;
	colours: Colour[];
	toolhead: { duct: boolean };
	allow_partial: boolean;
	/** the nozzle may touch printed plastic by this much (default 0.5 mm; 0 = strict) */
	graze_mm?: number;
};
export type Region = {
	part: string;
	piece: number;
	x_min: number;
	y_min: number;
	x_max: number;
	y_max: number;
	worst_mm: number;
	solid: string;
};
export type PhaseCheck = {
	phase: number;
	part: string;
	filament: string;
	ok: boolean;
	min_clearance_mm: number | null;
	pieces: number;
	failing_pieces: number;
	/** pieces the nozzle only grazes at an edge (allowed, up to graze_mm) */
	grazing_pieces: number;
	dropped_pieces: number;
	regions: Region[];
	regions_total: number;
};
export type OverprintCheck = {
	ok: boolean;
	printable: boolean;
	toolhead: string;
	phases: PhaseCheck[];
	dropped: { part: string; piece: number }[];
	skipped_parts: string[];
	map?: {
		png: string;
		x_mm: [number, number];
		y_mm: [number, number];
		legend: { key: string; label: string; colour: string }[];
	};
};
/** what an overprint job keeps (jobs.overprint) */
export type OverprintRecord = {
	colours: Colour[];
	toolhead: { name: string; duct: boolean };
	allow_partial: boolean;
	dropped: { part: string; piece: number }[];
	skipped_parts: string[];
	swaps?: number;
	phases:
		| {
				part: string;
				filament: string;
				ok: boolean;
				layers: number;
				lifted_travels: number;
				min_clearance_mm: number | null;
		  }[]
		| null;
};

export const overprintApi = {
	parts: (modelId: number) =>
		req<{ model_id: number; parts: OverprintPart[] }>(`/overprint/models/${modelId}/parts`),
	check: (b: OverprintBody) => req<OverprintCheck>('/overprint/check', json('POST', b)),
	create: (b: OverprintBody) =>
		req<ApiJob & { check: OverprintCheck }>('/overprint/jobs', json('POST', b))
};

/** The 3MF has parts to overprint (at least a base and one more). Other files answer 422: not an overprint model. */
export async function overprintParts(m: {
	id: number;
	filename: string;
}): Promise<OverprintPart[]> {
	if (!m.filename.toLowerCase().endsWith('.3mf')) return [];
	try {
		const r = await overprintApi.parts(m.id);
		return r.parts.length >= 2 ? r.parts : [];
	} catch {
		return [];
	}
}
