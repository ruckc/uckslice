import { redirect } from '@sveltejs/kit';

// the old slice list: slices live on each model's page; what is printing and waiting is the Queue
export function load() {
	redirect(307, '/queue');
}
