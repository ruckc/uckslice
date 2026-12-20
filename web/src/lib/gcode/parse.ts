/**
 * Client-side G-code parser for the layer preview.
 *
 * Handles G0/G1 (G2/G3 are approximated by their end point), absolute/relative XYZ and E
 * (G90/G91/M82/M83/G92), `;LAYER_CHANGE` / `;Z:` layer markers and `;TYPE:` feature comments
 * (OrcaSlicer / PrusaSlicer). Z is tracked per move, so brick-layer inner walls printed at
 * half-layer Z keep their real height. Without `;LAYER_CHANGE` markers a new layer starts
 * whenever an extruding move rises to a new Z.
 */

export const TRAVEL = 'Travel';

export type SegmentSet = {
	/** x,y,z pairs: 6 floats per segment, in layer order. */
	positions: Float32Array;
	/** Layer index of each segment (non-decreasing). */
	layers: Uint32Array;
};

export type ParsedGcode = {
	/** Extrusion segments keyed by feature type (the `;TYPE:` name). */
	types: Map<string, SegmentSet>;
	travel: SegmentSet;
	/** Nominal Z of each layer (from `;Z:` or the first extrusion). */
	layerZ: number[];
	min: [number, number, number];
	max: [number, number, number];
};

type Acc = { pos: number[]; layers: number[] };

const num = (s: string) => Number.parseFloat(s);

function pack(a: Acc): SegmentSet {
	return { positions: Float32Array.from(a.pos), layers: Uint32Array.from(a.layers) };
}

export function parseGcode(text: string): ParsedGcode {
	const hasMarkers = text.includes(';LAYER_CHANGE');
	const types = new Map<string, Acc>();
	const travel: Acc = { pos: [], layers: [] };
	const layerZ: number[] = [];
	const min: [number, number, number] = [Infinity, Infinity, Infinity];
	const max: [number, number, number] = [-Infinity, -Infinity, -Infinity];

	let x = 0,
		y = 0,
		z = 0,
		e = 0;
	let absXYZ = true,
		absE = true;
	let layer = hasMarkers ? -1 : 0;
	let type = 'Unknown';
	let pendingZ = false; // next ;Z: comment names the layer just opened
	let lastExtrudeZ = -Infinity;

	for (const raw of text.split('\n')) {
		const semi = raw.indexOf(';');
		if (semi === 0) {
			if (raw.startsWith(';LAYER_CHANGE')) {
				layer++;
				layerZ[layer] = NaN;
				pendingZ = true;
			} else if (pendingZ && raw.startsWith(';Z:')) {
				layerZ[layer] = num(raw.slice(3));
				pendingZ = false;
			} else if (raw.startsWith(';TYPE:')) {
				type = raw.slice(6).trim() || 'Unknown';
			}
			continue;
		}
		const line = (semi > 0 ? raw.slice(0, semi) : raw).trim();
		if (!line) continue;
		const words = line.split(/\s+/);
		const cmd = words[0].toUpperCase();
		if (cmd === 'G90') absXYZ = true;
		else if (cmd === 'G91') absXYZ = false;
		else if (cmd === 'M82') absE = true;
		else if (cmd === 'M83') absE = false;
		else if (cmd === 'G92') {
			for (const w of words.slice(1)) if (w[0].toUpperCase() === 'E') e = num(w.slice(1));
		} else if (cmd === 'G0' || cmd === 'G1' || cmd === 'G2' || cmd === 'G3') {
			let nx = x,
				ny = y,
				nz = z,
				de = 0;
			for (const w of words.slice(1)) {
				const v = num(w.slice(1));
				if (Number.isNaN(v)) continue;
				switch (w[0].toUpperCase()) {
					case 'X':
						nx = absXYZ ? v : x + v;
						break;
					case 'Y':
						ny = absXYZ ? v : y + v;
						break;
					case 'Z':
						nz = absXYZ ? v : z + v;
						break;
					case 'E':
						de = absE ? v - e : v;
						e = absE ? v : e + v;
						break;
				}
			}
			const moved = nx !== x || ny !== y;
			if (moved && layer >= 0) {
				const extruding = de > 1e-9;
				if (extruding && !hasMarkers && nz > lastExtrudeZ + 1e-6) {
					if (lastExtrudeZ > -Infinity) layer++;
					layerZ[layer] = nz;
				}
				if (extruding) lastExtrudeZ = nz;
				let acc = travel;
				if (extruding) {
					acc = types.get(type) ?? { pos: [], layers: [] };
					types.set(type, acc);
					if (Number.isNaN(layerZ[layer])) layerZ[layer] = nz;
					for (const [px, py, pz] of [
						[x, y, z],
						[nx, ny, nz]
					] as const) {
						if (px < min[0]) min[0] = px;
						if (py < min[1]) min[1] = py;
						if (pz < min[2]) min[2] = pz;
						if (px > max[0]) max[0] = px;
						if (py > max[1]) max[1] = py;
						if (pz > max[2]) max[2] = pz;
					}
				}
				acc.pos.push(x, y, z, nx, ny, nz);
				acc.layers.push(layer);
			}
			x = nx;
			y = ny;
			z = nz;
		}
	}
	const count = layerZ.length;
	for (let i = 0; i < count; i++) if (Number.isNaN(layerZ[i])) layerZ[i] = layerZ[i - 1] ?? 0;
	if (!types.size) {
		min.fill(0);
		max.fill(0);
	}
	return {
		types: new Map([...types].map(([k, v]) => [k, pack(v)])),
		travel: pack(travel),
		layerZ,
		min,
		max
	};
}

/** First segment index (not float index) whose layer is >= `layer`. */
export function firstSegment(set: SegmentSet, layer: number): number {
	let lo = 0,
		hi = set.layers.length;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (set.layers[mid] < layer) lo = mid + 1;
		else hi = mid;
	}
	return lo;
}

const KNOWN: Record<string, string> = {
	'Outer wall': '#ff7a1a',
	'Inner wall': '#2f9bff',
	'Overhang wall': '#ff3b6b',
	'Sparse infill': '#d6403a',
	'Internal solid infill': '#a26bd6',
	'Top surface': '#ffd23f',
	'Bottom surface': '#f2a516',
	Bridge: '#1fd3b0',
	'Internal Bridge': '#1fd3b0',
	'Gap infill': '#e8e8e8',
	Support: '#7fd13b',
	'Support interface': '#4aa30f',
	Skirt: '#bbbbbb',
	Brim: '#bbbbbb',
	Custom: '#888888',
	[TRAVEL]: '#9aa0a6'
};

export function typeColor(name: string): string {
	if (KNOWN[name]) return KNOWN[name];
	let h = 0;
	for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 360;
	return `hsl(${h} 65% 55%)`;
}
