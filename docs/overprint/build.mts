// Build a terrainprint tile with its real pipeline (read-only use of /workspace/ruckc/terrainprint) and save the
// placed parts as STL plus a JSON summary. Usage: node build.mts NAME LON LAT WIDTH_M EXAG OUTDIR
import { writeFileSync, mkdirSync } from 'node:fs';
import Module from '/workspace/ruckc/terrainprint/node_modules/manifold-3d/manifold.js';
import { Builder } from '/workspace/ruckc/terrainprint/src/lib/terrain/build.ts';
import { Settings } from '/workspace/ruckc/terrainprint/src/lib/terrain/settings.ts';
import { toStl } from '/workspace/ruckc/terrainprint/src/lib/terrain/export.ts';

const [name, lon, lat, width, exag, out] = process.argv.slice(2);
const s = Settings.parse({
	area: { lon: +lon, lat: +lat, widthM: +width, heightM: +width },
	machine: { id: 'ender5' },
	model: { widthMm: 200, exaggeration: +exag, resolutionMm: 0.5 },
	water: { mode: 'insert', streams: true },
	roads: { mode: 'inlay', detail: 'streets' },
	buildings: { enabled: true, mode: 'separate' },
	joints: { type: 'none' }
});
const b = new Builder({
	manifold: async () => { const m = await Module(); m.setup(); return m; },
	laz: async () => { throw new Error('no lidar'); }
});
const t0 = Date.now();
const r = await b.build(s, [], (text) => process.stderr.write(`  ${text}\n`));
const dir = `${out}/${name}`;
mkdirSync(dir, { recursive: true });
const parts = [];
for (const p of r.parts) {
	writeFileSync(`${dir}/${p.id}.stl`, toStl(p.placed));
	parts.push({ id: p.id, kind: p.kind, size: p.size });
}
writeFileSync(`${dir}/model.json`, JSON.stringify({ name, settings: s, size: r.size, range: r.range, source: r.source,
	warnings: r.warnings, parts, seconds: (Date.now() - t0) / 1000 }, null, 1));
console.log(name, r.size, r.range, r.source, parts.map((p) => p.id).join(' '));
console.log(r.warnings.join('\n'));
