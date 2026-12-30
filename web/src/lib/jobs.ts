import type { Bed } from './plate/scene';
import type { BenchmarkRun } from './benchmarks';
/** Typed client for the job endpoints of the uckslice backend (snake_case, as served). */

export type JobStatus = 'queued' | 'slicing' | 'done' | 'failed';
export type SendStatus = 'queued' | 'sending' | 'sent' | 'failed';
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
	send_status: SendStatus | null;
	send_error: string | null;
	sent_at: string | null;
	send_printer: string | null;
	uckprint_job_id: string | null;
	model_id: number | null;
	slicer_version: string | null;
	settings_sha256: string | null;
	benchmark: BenchmarkRun | null;
	created_at: string;
	finished_at: string | null;
};
export type JobLog = { id: number; status: JobStatus; error: string | null; log: string };

export const ACTIVE: JobStatus[] = ['queued', 'slicing'];
/** GET /api/jobs/{id}/print-status: the print in words (uckprint's state, blocked reason or error). */
export interface PrintStatus {
	stage: string; // none | uploading | upload_failed | held | queued | starting | printing | paused | completed | failed | cancelled | unknown
	message: string | null;
	printer: string;
	printer_name: string;
	status_url: string;
	blocked_reason?: string | null;
	error?: string | null;
	progress?: { percent: number | null; time_left_s: number | null; layer: number | null };
	/** what Print does now: print (idle: confirm and start), queue (busy: add to its queue), none (see reason) */
	action: 'print' | 'queue' | 'none';
	action_reason: string | null;
	printer_state: string | null;
	/** the printer can record a layer timelapse (camera + TIMELAPSE_FRAME macro) */
	timelapse_supported?: boolean;
	/** the global setting: every print where supported records a timelapse */
	timelapse_always?: boolean;
}

/** GET /api/prints/recent: past and current prints, newest first. */
export interface RecentPrint {
	id: number;
	job_id: number | null;
	model_id: number | null;
	printer: string;
	outcome: string;
	verdict: string | null;
	end_reason: string | null;
	started_at: string | null;
	ended_at: string | null;
	model_name: string | null;
	filament: string | null;
	nozzle: string | null;
	job_status: string | null;
	notes?: string | null;
	/** null (none) | rendering | ready | "failed: why" */
	timelapse: string | null;
}

export const isSending = (j: Pick<ApiJob, 'send_status'>) =>
	j.send_status === 'queued' || j.send_status === 'sending';
/** True while the job is slicing or its G-code is being uploaded: the UI keeps polling. */
export const isActive = (j: Pick<ApiJob, 'status' | 'send_status'>) =>
	ACTIVE.includes(j.status) || isSending(j);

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
	printStatus: async (id: number | string): Promise<PrintStatus> =>
		(await req(`/jobs/${id}/print-status`)).json(),
	async remove(id: number | string): Promise<void> {
		await req(`/jobs/${id}`, { method: 'DELETE' });
	},
	/** Queues the send (202); poll the job's send_status. Held in uckprint, never started. */
	resend: async (id: number | string, printer: string): Promise<ApiJob> =>
		(
			await req(`/jobs/${id}/resend`, {
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({ printer })
			})
		).json(),
	/** Print (idle printer: `confirm` = bed clear, filament and nozzle fitted) or add to the printer's queue (busy). */
	print: async (
		id: number | string,
		confirm = false,
		timelapse?: boolean
	): Promise<ApiJob & { action: 'print' | 'queue'; message: string; status_url: string }> =>
		(
			await req(`/jobs/${id}/print`, {
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify(timelapse === undefined ? { confirm } : { confirm, timelapse })
			})
		).json(),
	timelapseSetting: async (): Promise<{ always: boolean }> =>
		(await req('/settings/timelapse')).json(),
	setTimelapseSetting: async (always: boolean): Promise<{ always: boolean }> =>
		(
			await req('/settings/timelapse', {
				method: 'PUT',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({ always })
			})
		).json(),
	timelapseUrl: (printId: number) => `/api/prints/${printId}/timelapse.mp4`,
	renderTimelapse: async (printId: number): Promise<void> => {
		await req(`/prints/${printId}/timelapse`, { method: 'POST' });
	},
	/** finished prints nobody has judged yet (the dashboard) */
	needsVerdict: async (limit = 50): Promise<RecentPrint[]> =>
		(await req(`/prints/recent?needs_verdict=true&limit=${limit}`)).json(),
	recentPrints: async (limit = 30): Promise<RecentPrint[]> =>
		(await req(`/prints/recent?limit=${limit}`)).json(),
	printers: async (): Promise<{ id: string; name: string; bed?: Bed }[]> =>
		(await req('/printers')).json(),
	/** The job's model as a mesh for the 3D view (STEP/AMF converted to STL). */
	async model(id: string | number, modelName: string): Promise<File> {
		const res = await fetch(`/api/jobs/${id}/model`);
		if (!res.ok) throw new Error(`model: HTTP ${res.status}`);
		const converted = /\.(step|stp|amf)$/i.test(modelName);
		return new File(
			[await res.blob()],
			converted ? modelName.replace(/\.[^.]+$/, '.stl') : modelName
		);
	}
};
