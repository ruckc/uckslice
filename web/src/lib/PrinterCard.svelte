<script lang="ts">
	import { Badge, Button, Card, Checkbox, ProgressBar, Select, toasts } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import CameraView from './CameraView.svelte';
	import {
		operatorApi,
		poll,
		type OperatorRequest,
		type PrinterInfo,
		type PrinterStatus,
		type Readiness
	} from './operator.svelte';

	let {
		printer,
		filaments,
		requests,
		onchange
	}: {
		printer: PrinterInfo;
		filaments: string[];
		requests: OperatorRequest[];
		onchange: () => void;
	} = $props();

	let status = $state<PrinterStatus | null>(null);
	let readiness = $state<Readiness | null>(null);
	let clear = $state(false);
	let filament = $state<string | null>(null);
	let nozzle = $state<string | null>(null);
	let busy = $state(false);
	let error = $state('');

	const mine = $derived(requests.filter((r) => r.printer_id === printer.id));

	async function refresh() {
		const [s, r] = await Promise.allSettled([
			operatorApi.status(printer.id),
			operatorApi.readiness(printer.id)
		]);
		if (s.status === 'fulfilled') status = s.value;
		else status = { available: false, reason: 'backend', message: `Backend error: ${s.reason}` };
		if (r.status === 'fulfilled') {
			readiness = r.value;
			// Pre-fill the form from the last declaration once, never overwrite the user's edits.
			filament ??= r.value.filament;
			nozzle ??= r.value.nozzle;
		}
	}
	onMount(() => {
		nozzle = printer.nozzles.length === 1 ? printer.nozzles[0] : null;
		void refresh();
		return poll(refresh);
	});

	async function markReady() {
		if (!clear || !filament || !nozzle) return;
		busy = true;
		error = '';
		try {
			readiness = await operatorApi.setReadiness(printer.id, { state: 'ready', filament, nozzle });
			clear = false;
			toasts.success(`${printer.name} marked ready`);
			onchange();
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		} finally {
			busy = false;
		}
	}
	async function needsReset() {
		busy = true;
		error = '';
		try {
			readiness = await operatorApi.setReadiness(printer.id, {
				state: 'needs_reset',
				reason: 'set by operator'
			});
			toasts.success(`${printer.name} flagged as needing reset`);
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		} finally {
			busy = false;
		}
	}

	const fmtTime = (s: number | null | undefined) => {
		if (s == null) return '–';
		const h = Math.floor(s / 3600);
		const m = Math.floor((s % 3600) / 60);
		return h ? `${h}h ${m}m` : `${m}m`;
	};
	const fmtTemp = (t?: { actual: number | null; target: number | null }) =>
		t ? `${t.actual?.toFixed(0) ?? '–'}°C${t.target ? ` → ${t.target.toFixed(0)}°C` : ''}` : '–';
	const ready = $derived(readiness?.state === 'ready');
</script>

<Card padding="md" data-testid={`printer-${printer.id}`}>
	{#snippet header()}
		<div class="head">
			<strong>{printer.name}</strong>
			<Badge intent={ready ? 'success' : 'warning'} data-testid="readiness-badge">
				{ready ? 'Ready' : 'Needs reset'}
			</Badge>
		</div>
	{/snippet}

	{#if status?.available && status.camera_ids?.length}
		<section aria-label="Camera">
			{#each status.camera_ids as cid (cid)}
				<CameraView id={cid} label={printer.name} />
			{/each}
		</section>
	{/if}

	<section aria-label="Live status">
		{#if status === null}
			<p class="muted">Loading status…</p>
		{:else if !status.available}
			<p class="warn" data-testid="status-unavailable">{status.message}</p>
		{:else}
			{#if status.connection === 'released'}
				<p class="warn" data-testid="released">
					Released to another program (e.g. OctoPrint): uckprint can't print on it until it is
					claimed back.
				</p>
			{:else if status.connection !== 'connected'}
				<p class="warn">Printer {status.connection}{status.error ? `: ${status.error}` : ''}</p>
			{/if}
			<div class="grid">
				<span class="k">State</span><span data-testid="state">{status.state}</span>
				<span class="k">Bed</span><span>{fmtTemp(status.temperatures.bed)}</span>
				<span class="k">Tool</span><span>{fmtTemp(status.temperatures.tool0)}</span>
				<span class="k">File</span><span>{status.current_job.file ?? 'none'}</span>
				<span class="k">Time left</span><span>{fmtTime(status.progress.time_left_s)}</span>
				<span class="k">Queue</span><span>
					{status.queue.length ?? 0} job{status.queue.length === 1 ? '' : 's'}{status.queue
						.blocked_reason
						? ` (${status.queue.blocked_reason.replaceAll('_', ' ')})`
						: ''}
				</span>
			</div>
			{#if status.progress.percent != null}
				<ProgressBar
					value={Math.round(status.progress.percent)}
					label="Job progress"
					showValue
					size="sm"
				/>
			{/if}
		{/if}
	</section>

	<section aria-label="Readiness">
		<h3>Readiness</h3>
		{#if readiness}
			<div class="grid">
				<span class="k">Filament</span><span>{readiness.filament ?? 'none declared'}</span>
				<span class="k">Nozzle</span><span>
					{readiness.nozzle ? `${readiness.nozzle} mm` : 'none declared'}
				</span>
				<span class="k">Confirmed</span>
				<span>
					{readiness.confirmed_at ? new Date(readiness.confirmed_at).toLocaleString() : 'never'}
					{readiness.confirmed_by ? `by ${readiness.confirmed_by}` : ''}
				</span>
				{#if !ready && readiness.reason}
					<span class="k">Why</span><span>{readiness.reason}</span>
				{/if}
			</div>
		{/if}
		{#each mine as r (r.id)}
			<p class="req">Operator request: {r.message || r.action}</p>
		{/each}

		<form
			class="form"
			onsubmit={(e) => {
				e.preventDefault();
				void markReady();
			}}
		>
			<p class="note">
				Marking ready is <strong>your declaration</strong> that this machine is physically reset:
				bed clear, and the filament and nozzle below actually loaded. The model's
				<code>start_print</code>
				is refused until you do this, and uckprint starts no queued job either.
			</p>
			<Checkbox label="Bed is clear" bind:checked={clear} />
			<Select
				label="Filament loaded"
				options={filaments.map((f) => ({ value: f, label: f.toUpperCase() }))}
				bind:value={filament}
			/>
			<Select
				label="Nozzle installed"
				options={printer.nozzles.map((n) => ({ value: n, label: `${n} mm` }))}
				bind:value={nozzle}
			/>
			{#if error}<p class="warn" role="alert">{error}</p>{/if}
			<div class="actions">
				<Button type="submit" intent="primary" disabled={busy || !clear || !filament || !nozzle}>
					Mark ready
				</Button>
				<Button type="button" variant="minimal" disabled={busy || !ready} onclick={needsReset}>
					Needs reset
				</Button>
			</div>
		</form>
	</section>
</Card>

<style>
	.head {
		display: flex;
		align-items: center;
		gap: 0.75rem;
	}
	section + section {
		margin-top: 1rem;
		padding-top: 0.75rem;
		border-top: 1px solid var(--tr-border, rgba(128, 128, 128, 0.3));
	}
	h3 {
		margin: 0 0 0.5rem;
		font-size: 0.95rem;
	}
	.grid {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.25rem 1rem;
		margin-bottom: 0.5rem;
	}
	.k,
	.muted {
		opacity: 0.7;
	}
	.warn {
		color: var(--tr-warning, #b45309);
		margin: 0;
	}
	.req {
		font-weight: 600;
	}
	.form {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		margin-top: 0.75rem;
	}
	.note {
		margin: 0;
		font-size: 0.85rem;
		opacity: 0.85;
	}
	.actions {
		display: flex;
		gap: 0.5rem;
	}
</style>
