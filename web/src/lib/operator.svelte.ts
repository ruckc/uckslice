/** Operator-side API (printer status, readiness, operator requests, #25) plus a shared open-request counter. */

export type PrinterInfo = {
	id: string;
	name: string;
	nozzles: string[];
	public_path?: string | null;
	public_url?: string | null;
	has_api_key: boolean;
};
export type PrinterStatus =
	| { available: false; reason: string; message: string }
	| {
			available: true;
			state: string | null;
			flags: Record<string, boolean>;
			temperatures: Record<string, { actual: number | null; target: number | null }>;
			current_job: { file: string | null };
			progress: { percent: number | null; print_time_s: number | null; time_left_s: number | null };
	  };
export type Readiness = {
	printer_id: string;
	state: 'needs_reset' | 'ready';
	filament: string | null;
	nozzle: string | null;
	reason: string | null;
	confirmed_at: string | null;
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

export const operatorApi = {
	printers: () => json<PrinterInfo[]>('/api/printers'),
	filaments: async () => (await json<{ filaments: string[] }>('/api/profiles')).filaments,
	status: (id: string) => json<PrinterStatus>(`/api/printers/${id}/status`),
	readiness: (id: string) => json<Readiness>(`/api/printers/${id}/readiness`),
	setReadiness: (
		id: string,
		body: { state: string; filament?: string; nozzle?: string; reason?: string }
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
