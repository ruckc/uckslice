// Usage: npm run build && npm run screenshot  (starts `vite preview`, shoots the Slice page)
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { chromium } from 'playwright';

const port = 4173;
const server = spawn(
	process.execPath,
	['node_modules/vite/bin/vite.js', 'preview', '--port', String(port), '--strictPort'],
	{
		stdio: 'inherit'
	}
);
try {
	const url = `http://localhost:${port}/`;
	for (let i = 0; i < 60; i++) {
		try {
			if ((await fetch(url)).ok) break;
		} catch {
			/* retry */
		}
		await new Promise((r) => setTimeout(r, 500));
	}
	const browser = await chromium.launch({
		args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']
	});
	const ctx = await browser.newContext({
		viewport: { width: 1440, height: 900 },
		deviceScaleFactor: 1
	});
	const page = await ctx.newPage();
	await page.goto(url);
	await page.getByRole('heading', { name: 'Slice' }).first().waitFor();
	await page.getByRole('combobox', { name: 'Printer' }).filter({ hasText: 'Ender 5' }).waitFor();
	mkdirSync('shots', { recursive: true });
	await page.screenshot({ path: 'shots/slice.png' });
	// Plate view with the 20 mm test cube loaded.
	await page.locator('input[type=file]').first().setInputFiles('../engine/orca/test-cube-20mm.stl');
	await page.getByText('Size 20.0 x 20.0 x 20.0 mm').waitFor();
	await page.waitForTimeout(500);
	await page.screenshot({ path: 'shots/plate.png', fullPage: true });
	await browser.close();
} finally {
	server.kill();
}
