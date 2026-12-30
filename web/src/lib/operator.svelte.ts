/** Operator-side API (printer status and readiness from uckprint, operator requests, #25) plus a shared
 * open-request counter. */

export type PrinterInfo = {
	id: string;
	name: string;
	nozzles: string[];
	/** toolheads it takes (fdm, laser, cnc) */
	tools?: string[];
	/** what this printer last printed (else last sliced for it) */
	last_filament?: string | null;
};
export type PrinterStatus =
	| { available: false; reason: string; message: string }
	| {
			available: true;
			/** uckprint: released = handed to another program (e.g. OctoPrint), can't print here */
			connection: 'disconnected' | 'connecting' | 'connected' | 'error' | 'released';
			state: string;
			error: string | null;
			temperatures: Record<string, { actual: number | null; target: number | null }>;
			current_job: {
				file: string | null;
				state: string | null;
				uckslice_job_id: string | null;
				/** waiting at an overprint colour swap (uckprint >= 0.7), else null */
				filament_swap?: FilamentSwap | null;
			};
			progress: {
				percent: number | null;
				print_time_s: number | null;
				time_left_s: number | null;
				layer: number | null;
			};
			queue: { paused?: boolean; length?: number; blocked_reason?: string | null };
			/** cameras uckprint has on this printer; shown through /api/cameras/{id}/... */
			camera_ids: string[];
			/** the firmware has a camera light (uckprint firmware.capabilities.light) */
			light_supported?: boolean;
			/** the firmware has the TIMELAPSE_FRAME macro */
			timelapse_supported?: boolean;
			light?: LightState | null;
	  };
/** an overprint job waits for the next colour: COLOR, and which swap of how many */
export type FilamentSwap = { color: string; index: number; count: number };
export type LightState = { on: boolean; brightness: number; color: string };
export type Readiness = {
	printer_id: string;
	state: 'needs_reset' | 'ready';
	filament: string | null;
	nozzle: string | null;
	/** laser/CNC: the declared toolhead, and for CNC the fitted bit */
	tool?: 'fdm' | 'laser' | 'cnc' | null;
	bit?: { type: string; diameter_mm: number } | null;
	reason: string | null;
	confirmed_at: string | null;
	confirmed_by: string | null;
	/** false: uckprint could not be asked; `reason` says why */
	available: boolean;
};
export type OperatorRequest = {
	id: number;
	printer_id: string;
	action: string;
	message: string | null;
	status: string;
	created_at: string;
};

async function json<T>(url: string, init?: RequestInit): Promise<T> {
	const res = await fetch(url, init);
	if (!res.ok) {
		let detail = `${res.status} ${res.statusText}`;
		try {
			const body = await res.json();
			if (body?.detail)
				detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
		} catch {
			/* keep status text */
		}
		throw new Error(detail);
	}
	return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

export interface Firmware {
	name: string;
	description: string;
	klipper_version: string | null;
	sha256: string | null;
	size_bytes: number | null;
	printer: string | null;
	download_url: string;
	config_url: string;
}

/** One job waiting in a printer's queue (uckprint's order). job_id is null for jobs uckslice didn't send. */
export interface QueueItem {
	uckprint_job_id: string;
	name: string | null;
	filament: string | null;
	nozzle: string | null;
	tool: string;
	blocked_reason: string | null;
	/** uploaded but held: never starts on its own */
	held: boolean;
	job_id: number | null;
	model_id: number | null;
}

export interface ControlInfo {
	nozzle_max_c: number;
	bed_max_c: number;
	/** the hotend's longest safe plain retract (Ender 5 Microswiss NG: 1.5 mm) */
	retract_max_mm: number;
	extrude_min_c: number;
	presets: { filament: string; nozzle: number; bed: number }[];
}
export type ControlAction =
	| { action: 'home'; axes: ('x' | 'y' | 'z')[] }
	| { action: 'set_temperature'; heater: 'tool0' | 'bed'; target: number }
	| { action: 'cooldown' | 'emergency_stop' | 'connect' | 'motors_off' | 'unload' }
	| { action: 'move'; x?: number; y?: number; z?: number; speed_mm_s?: number }
	| { action: 'extrude'; length_mm: number; speed_mm_s?: number }
	| { action: 'fan'; speed: number }
	| { action: 'light'; on: boolean; brightness?: number; color?: string }
	| { action: 'set_work_origin'; axes: ('x' | 'y' | 'z')[] };
const post = <T>(url: string, body?: unknown) =>
	json<T>(url, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: body === undefined ? undefined : JSON.stringify(body)
	});

/** material display names (PLA+, Silk PLA...), filled by operatorApi.filaments() */
export const filamentLabels = $state<Record<string, string>>({});
export const filamentLabel = (id: string) => filamentLabels[id] ?? id.toUpperCase();

export const operatorApi = {
	controls: (id: string) => json<ControlInfo>(`/api/printers/${id}/controls`),
	/** relayed to uckprint; 202 = queued to the printer. `at` is when, for reading the printer's replies after it */
	control: (id: string, body: ControlAction) =>
		post<{ accepted: boolean; at: number }>(`/api/printers/${id}/control`, body),
	gcode: (id: string, lines: string[], whilePrinting = false) =>
		post<{ accepted: boolean; at: number }>(`/api/printers/${id}/gcode`, {
			lines,
			while_printing: whilePrinting
		}),
	console: (id: string, since: number) =>
		json<{ lines: { at: number; line: string }[]; now: number }>(
			`/api/printers/${id}/console?since=${since}`
		),
	queueOp: (id: string, op: 'pause' | 'resume') => post<unknown>(`/api/printers/${id}/queue/${op}`),
	queue: (id: string) => json<QueueItem[]>(`/api/printers/${id}/queue`),
	removeFromQueue: (id: string, ujid: string) =>
		json<void>(`/api/printers/${id}/queue/${ujid}`, { method: 'DELETE' }),
	/** idle printer: the person confirmed bed clear and the next job's filament and nozzle; uckprint starts it */
	startNext: (id: string) =>
		json<{ started: QueueItem }>(`/api/printers/${id}/start-next`, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ confirm: true })
		}),
	printers: () => json<PrinterInfo[]>('/api/printers'),
	firmware: () => json<Firmware[]>('/api/firmware'),
	filaments: async () => {
		const l = await json<{ filaments: string[]; filament_info?: { id: string; label: string }[] }>(
			'/api/profiles'
		);
		for (const f of l.filament_info ?? []) filamentLabels[f.id] = f.label;
		return l.filaments;
	},
	status: (id: string) => json<PrinterStatus>(`/api/printers/${id}/status`),
	/** pause, resume or cancel what the printer is printing now */
	jobAction: (id: string, action: 'pause' | 'resume' | 'cancel') =>
		json<{ action: string }>(`/api/printers/${id}/job-action`, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ action })
		}),
	readiness: (id: string) => json<Readiness>(`/api/printers/${id}/readiness`),
	setReadiness: (
		id: string,
		body: {
			state: string;
			tool?: 'fdm' | 'laser' | 'cnc';
			filament?: string;
			nozzle?: string;
			bit?: { type: 'flat' | 'ball' | 'v'; diameter_mm: number };
			reason?: string;
		}
	) =>
		json<Readiness>(`/api/printers/${id}/readiness`, {
			method: 'PUT',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify(body)
		}),
	requests: () => json<OperatorRequest[]>('/api/operator-requests'),
	resolve: (id: number) => json<void>(`/api/operator-requests/${id}/resolve`, { method: 'POST' })
};

/** Shared across the nav (layout) and the /printers page. */
export const openRequests = $state({ count: 0 });

export async function refreshOpenRequests(): Promise<OperatorRequest[] | null> {
	try {
		const list = await operatorApi.requests();
		openRequests.count = list.length;
		return list;
	} catch {
		return null;
	}
}

/** Poll every `ms` while the tab is visible. Returns a stop function. */
export function poll(fn: () => unknown, ms = 10_000): () => void {
	const tick = () => {
		if (document.visibilityState === 'visible') void fn();
	};
	const t = setInterval(tick, ms);
	document.addEventListener('visibilitychange', tick);
	return () => {
		clearInterval(t);
		document.removeEventListener('visibilitychange', tick);
	};
}
