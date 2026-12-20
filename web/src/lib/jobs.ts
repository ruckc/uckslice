/** Typed client for the job endpoints of the uckslice backend (snake_case, as served). */

export type JobStatus = 'queued' | 'slicing' | 'done' | 'failed';
export type ApiJob = {
	id: number;
	printer: string;
	nozzle: string;
	filament: string;
	brick_layers: boolean;
	model_name: string;
	status: JobStatus;
	error: string | null;
	sent: boolean;
	created_at: string;
	finished_at: string | null;
};
export type JobLog = { id: number; status: JobStatus; error: string | null; log: string };

export const ACTIVE: JobStatus[] = ['queued', 'slicing'];
export const isActive = (j: Pick<ApiJob, 'status'>) => ACTIVE.includes(j.status);

async function req(path: string, init?: RequestInit): Promise<Response> {
	const res = await fetch(`/api${path}`, init);
	if (!res.ok) {
		let detail = `HTTP ${res.status}`;
		try {
			const body = await res.json();
			if (typeof body.detail === 'string') detail = body.detail;
		} catch {
			/* keep status text */
		}
		throw new Error(detail);
	}
	return res;
}

export const jobsApi = {
	list: async (): Promise<ApiJob[]> => (await req('/jobs')).json(),
	get: async (id: number | string): Promise<ApiJob> => (await req(`/jobs/${id}`)).json(),
	log: async (id: number | string): Promise<JobLog> => (await req(`/jobs/${id}/log`)).json(),
	gcode: async (id: number | string): Promise<string> => (await req(`/jobs/${id}/gcode`)).text(),
	gcodeUrl: (id: number | string) => `/api/jobs/${id}/gcode`,
	async remove(id: number | string): Promise<void> {
		await req(`/jobs/${id}`, { method: 'DELETE' });
	},
	/** Uploads and selects on the chosen printer's OctoPrint; the backend never starts the print. */
	resend: async (id: number | string, printer: string): Promise<ApiJob> =>
		(
			await req(`/jobs/${id}/resend`, {
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({ printer })
			})
		).json(),
	printers: async (): Promise<{ id: string; name: string }[]> => (await req('/printers')).json()
};
