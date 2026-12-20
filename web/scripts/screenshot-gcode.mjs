// Usage: npm run build && npm run screenshot:gcode
// Starts `vite preview`, mocks /api for job 1 with the brick-on sample G-code, shoots /jobs/1.
import { spawn } from 'node:child_process';
import { mkdirSync, readFileSync } from 'node:fs';
import { chromium } from 'playwright';

const port = 4174;
const sample = process.env.SAMPLE ?? '../engine/orca/samples/cube_brick_on.gcode';
const out = process.env.OUT ?? 'shots/gcode-brick.png';
const server = spawn(
	process.execPath,
	['node_modules/vite/bin/vite.js', 'preview', '--port', String(port), '--strictPort'],
	{ stdio: 'inherit' }
);
try {
	const base = `http://localhost:${port}`;
	for (let i = 0; i < 60; i++) {
		try {
			if ((await fetch(base)).ok) break;
		} catch {
			/* retry */
		}
		await new Promise((r) => setTimeout(r, 500));
	}
	const browser = await chromium.launch({
		args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']
	});
	const ctx = await browser.newContext({
		viewport: { width: 1280, height: 800 },
		deviceScaleFactor: 1
	});
	const page = await ctx.newPage();
	const json = (/** @type {unknown} */ body) => ({
		contentType: 'application/json',
		body: JSON.stringify(body)
	});
	await page.route('**/api/printers', (r) =>
		r.fulfill(
			json([
				{ id: 'ender5', name: 'Ender 5' },
				{ id: 'a350', name: 'Snapmaker A350' }
			])
		)
	);
	await page.route('**/api/jobs/1', (r) =>
		r.fulfill(
			json({
				id: 1,
				printer: 'ender5',
				nozzle: '0.4',
				filament: 'pla',
				brick_layers: true,
				model_name: 'cube.stl',
				status: 'done',
				error: null,
				sent: false,
				created_at: '2026-12-19 10:00:00',
				finished_at: '2026-12-19 10:01:00'
			})
		)
	);
	await page.route('**/api/jobs/1/log', (r) =>
		r.fulfill(json({ id: 1, status: 'done', error: null, log: 'Slicing done.' }))
	);
	await page.route('**/api/jobs/1/gcode', (r) =>
		r.fulfill({ contentType: 'text/plain', body: readFileSync(sample, 'utf8') })
	);
	await page.goto(`${base}/jobs/1`);
	await page.getByTestId('gcode-viewer').waitFor();
	// Focus on a few layers and exaggerate Z so the half-layer inner-wall stagger is visible.
	const [lo, hi] = [3, 6];
	await page.evaluate(() => document.fonts.ready);
	const thumbs = page.getByRole('slider');
	await thumbs.first().waitFor();
	const n = await thumbs.count();
	console.log('sliders', n);
	for (const [i, target] of [[0, lo]]) {
		await thumbs.nth(i).focus();
		for (let k = 0; k < target; k++) await page.keyboard.press('ArrowRight');
	}
	await thumbs.nth(1).focus();
	await page.keyboard.press('End');
	for (let k = 0; k < 99 - hi; k++) await page.keyboard.press('ArrowLeft');
	await thumbs.nth(2).focus();
	for (let k = 0; k < 7; k++) await page.keyboard.press('ArrowRight');
	// Hide infill so the outer/inner wall stagger stands out.
	for (const name of ['Sparse infill', 'Internal solid infill', 'Internal Bridge'])
		await page.getByRole('checkbox', { name }).uncheck();
	await page.getByRole('button', { name: 'Zoom to layers' }).click();
	await page.waitForTimeout(500);
	mkdirSync('shots', { recursive: true });
	await page.screenshot({ path: out });
	await browser.close();
} finally {
	server.kill();
}
