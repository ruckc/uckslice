// Usage: npm run build && npm run screenshot:auth
// Shoots the avatar menu and the MCP tokens page with /auth/me and /api mocked, plus a 401 -> login redirect check.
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
			if ((await fetch(base + '/')).ok) break;
		} catch {
			/* retry */
		}
		await new Promise((r) => setTimeout(r, 500));
	}
	const browser = await chromium.launch();
	mkdirSync('shots', { recursive: true });
	const json = (/** @type {unknown} */ body, status = 200) => ({
		status,
		contentType: 'application/json',
		body: JSON.stringify(body)
	});
	const ctx = await browser.newContext({ viewport: { width: 1200, height: 800 } });
	const page = await ctx.newPage();
	await ctx.route('**/auth/me', (r) =>
		r.fulfill(
			json({
				auth: 'oidc',
				user: {
					provider: 'google',
					sub: '1',
					email: 'alice@example.com',
					name: 'Alice Example',
					picture: null
				}
			})
		)
	);
	await ctx.route('**/api/printers', (r) => r.fulfill(json([])));
	await ctx.route('**/api/tokens', (r) =>
		r.fulfill(
			json([
				{
					id: 1,
					name: 'claude-desktop',
					prefix: 'uck_ab12',
					created_at: '2026-12-19 10:00:00',
					last_used_at: null,
					revoked_at: null,
					scopes: ['uckslice.read', 'uckslice.slice'],
					created_by: 'alice@example.com'
				}
			])
		)
	);
	await page.goto(base + '/settings/tokens');
	await page.getByRole('heading', { name: 'MCP tokens' }).first().waitFor();
	await page.getByRole('button', { name: /Account/ }).click();
	await page.getByText('Log out').first().waitFor();
	await page.waitForTimeout(500);
	await page.screenshot({ path: 'shots/auth-user-menu.png' });
	await page.keyboard.press('Escape');
	await page.screenshot({ path: 'shots/auth-tokens.png' });

	// An unauthenticated session is sent to the login URL.
	const ctx2 = await browser.newContext();
	const p2 = await ctx2.newPage();
	await ctx2.route('**/auth/me', (r) => r.fulfill(json({ auth: 'oidc', user: null }, 401)));
	await ctx2.route('**/auth/login**', (r) => r.fulfill({ status: 200, body: 'login page' }));
	await p2.goto(base + '/jobs');
	await p2.waitForURL(/\/auth\/login\?next=%2Fjobs/);
	console.log('401 redirect OK ->', p2.url());
	await browser.close();
} finally {
	server.kill();
}
