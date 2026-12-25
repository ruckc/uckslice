import { redirect } from '@sveltejs/kit';
import type { PageLoad } from './$types';

/** The catalog is the start page: models are uploaded there, then sliced on their page (/models/<id>). */
export const load = (() => {
	redirect(307, '/models');
}) satisfies PageLoad;
