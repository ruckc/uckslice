// Usage: API_URL=http://localhost:8080 npm run build && npm run screenshot:settings
// Needs a running backend (the proxy in vite.config.ts forwards /api). Shoots the Slice page with the custom
// settings panel open, and the derived-profile manager.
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
	mkdirSync('shots', { recursive: true });

	await page.goto(base + '/');
	await page.getByRole('combobox', { name: 'Printer' }).filter({ hasText: 'Ender 5' }).waitFor();
	await page.getByRole('button', { name: 'Custom settings' }).click();
	const dlg = page.getByRole('dialog');
	await dlg.getByText('Wall loops').first().waitFor();
	await dlg.getByRole('textbox', { name: 'Wall loops' }).fill('5');
	await dlg.getByRole('treeitem', { name: /^Strength/ }).click();
	await dlg.getByText('1 modified').first().waitFor();
	await page.waitForTimeout(500);
	await page.screenshot({ path: 'shots/settings-panel.png' });
	await dlg.getByRole('button', { name: 'Done' }).click();
	await page.screenshot({ path: 'shots/slice-overrides.png' });

	await page.goto(base + '/profiles/derived');
	await page.getByRole('button', { name: /Tree support/ }).click();
	await page.getByText('support_type').first().waitFor();
	await page.screenshot({ path: 'shots/derived-profiles.png' });
	await browser.close();
} finally {
	server.kill();
}
