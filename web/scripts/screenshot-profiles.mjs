// Usage: npm run build && node scripts/screenshot-profiles.mjs  (start the API on :8080 first, else mock data is shown)
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { chromium } from 'playwright';

const port = 4174;
const server = spawn(
	process.execPath,
	['node_modules/vite/bin/vite.js', 'preview', '--port', String(port), '--strictPort'],
	{ stdio: 'inherit' }
);
try {
	const url = `http://localhost:${port}/profiles`;
	for (let i = 0; i < 60; i++) {
		try {
			if ((await fetch(url)).ok) break;
		} catch {
			/* retry */
		}
		await new Promise((r) => setTimeout(r, 500));
	}
	const browser = await chromium.launch();
	const ctx = await browser.newContext({
		viewport: { width: 1440, height: 900 },
		deviceScaleFactor: 1
	});
	const page = await ctx.newPage();
	await page.goto(url);
	await page.getByRole('heading', { name: 'Profiles' }).first().waitFor();
	await page.getByText('valid', { exact: true }).first().waitFor();
	mkdirSync('shots', { recursive: true });
	await page.screenshot({ path: 'shots/profiles.png' });
	await browser.close();
} finally {
	server.kill();
}
