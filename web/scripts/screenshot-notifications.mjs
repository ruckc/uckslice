// Usage: npm run build && npm run screenshot:notifications
// Shoots /settings/notifications (secure context and simulated plain-HTTP) and validates the manifest.
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { chromium } from 'playwright';

const port = 4175;
const server = spawn(
	process.execPath,
	['node_modules/vite/bin/vite.js', 'preview', '--port', String(port), '--strictPort'],
	{ stdio: 'inherit' }
);
try {
	const base = `http://localhost:${port}`;
	for (let i = 0; i < 60; i++) {
		try {
			if ((await fetch(base + '/')).ok) break;
		} catch {
			/* retry */
		}
		await new Promise((r) => setTimeout(r, 500));
	}
	// Manifest validity.
	const m = await (await fetch(base + '/manifest.webmanifest')).json();
	const need = ['name', 'start_url', 'display', 'icons'];
	for (const k of need) if (!m[k]) throw new Error(`manifest missing ${k}`);
	/** @type {(size: string, purpose: string) => boolean} */
	const has = (size, purpose) =>
		m.icons.some(
			(/** @type {{sizes: string, purpose: string}} */ i) =>
				i.sizes === size && i.purpose === purpose
		);
	for (const [sz, pu] of [
		['192x192', 'any'],
		['512x512', 'any'],
		['192x192', 'maskable'],
		['512x512', 'maskable']
	])
		if (!has(sz, pu)) throw new Error(`manifest missing ${sz} ${pu} icon`);
	for (const i of /** @type {{src: string}[]} */ (m.icons)) {
		const r = await fetch(base + i.src);
		if (!r.ok || r.headers.get('content-type') !== 'image/png')
			throw new Error(`bad icon ${i.src}`);
	}
	console.log('manifest OK');

	const browser = await chromium.launch();
	mkdirSync('shots', { recursive: true });
	for (const [name, insecure] of [
		['notifications', false],
		['notifications-http', true]
	]) {
		const ctx = await browser.newContext({ viewport: { width: 1200, height: 800 } });
		const page = await ctx.newPage();
		if (insecure)
			await page.addInitScript(() =>
				Object.defineProperty(window, 'isSecureContext', { value: false })
			);
		await page.goto(base + '/settings/notifications');
		await page.getByRole('heading', { name: 'Notifications' }).first().waitFor();
		await page.getByTestId('push-status').waitFor();
		console.log(name, '->', await page.getByTestId('push-status').innerText());
		await page.screenshot({ path: `shots/${name}.png` });
		await ctx.close();
	}
	await browser.close();
} finally {
	server.kill();
}
