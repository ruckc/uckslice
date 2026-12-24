import { redirect } from '@sveltejs/kit';
import type { PageLoad } from './$types';

/** The catalog is the start page: models are uploaded there, then sliced from their page (/models/<id>/slice). */
export const load = (() => {
	redirect(307, '/models');
}) satisfies PageLoad;
