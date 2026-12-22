import { redirect } from '@sveltejs/kit';

/** The catalog is the start page: models are uploaded there, then sliced from their page (/models/<id>/slice). */
export function load() {
	redirect(307, '/models');
}
