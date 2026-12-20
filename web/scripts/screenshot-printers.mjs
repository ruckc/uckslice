// Usage: API_URL=http://localhost:8080 npm run build && npm run screenshot:printers
// Needs a running backend. Shoots the operator /printers page (cards, readiness, operator requests).
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { chromium } from 'playwright';

const port = 4176;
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
		args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']
	});
	const page = await (
		await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
	).newPage();
	mkdirSync('docs', { recursive: true });
	await page.goto(base + '/printers');
	await page.getByTestId('printer-ender5').waitFor();
	await page.getByTestId('requests').waitFor();
	await page.getByTestId('status-unavailable').first().waitFor();
	await page.waitForTimeout(500);
	await page.screenshot({ path: 'docs/printers.png', fullPage: true });
	await browser.close();
} finally {
	server.kill();
}
