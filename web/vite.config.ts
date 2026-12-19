import { sveltekit } from '@sveltejs/kit/vite';
import adapter from '@sveltejs/adapter-node';
import { defineConfig } from 'vite';

export default defineConfig({
	plugins: [sveltekit({ adapter: adapter() })],
	server: {
		// Real backend (when running) is proxied; the client falls back to mock data otherwise.
		proxy: {
			'/api': { target: process.env.API_URL ?? 'http://localhost:8080', changeOrigin: true }
		}
	}
});
