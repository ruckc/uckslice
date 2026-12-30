<script lang="ts">
	import {
		Badge,
		Button,
		Callout,
		Card,
		Checkbox,
		ConfirmPopover,
		NumberInput,
		ProgressBar,
		SegmentedControl,
		Select,
		toasts
	} from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import CameraLight from './CameraLight.svelte';
	import CameraView from './CameraView.svelte';
	import QueueList from './jobs/QueueList.svelte';
	import {
		filamentLabel,
		operatorApi,
		poll,
		type OperatorRequest,
		type PrinterInfo,
		type PrinterStatus,
		type QueueItem,
		type Readiness
	} from './operator.svelte';

	let {
		printer,
		filaments,
		requests,
		onchange,
		link = true
	}: {
		printer: PrinterInfo;
		filaments: string[];
		requests: OperatorRequest[];
		onchange: () => void;
		/** the name links to the printer's own page (not on that page) */
		link?: boolean;
	} = $props();

	let status = $state<PrinterStatus | null>(null);
	let readiness = $state<Readiness | null>(null);
	let queue = $state<QueueItem[]>([]);
	let clear = $state(false);
	let filament = $state<string | null>(null);
	let nozzle = $state<string | null>(null);
	let busy = $state(false);
	let error = $state('');

	const mine = $derived(requests.filter((r) => r.printer_id === printer.id));

	async function refresh() {
		const [s, r, q] = await Promise.allSettled([
			operatorApi.status(printer.id),
			operatorApi.readiness(printer.id),
			operatorApi.queue(printer.id)
		]);
		if (q.status === 'fulfilled') queue = q.value;
		if (s.status === 'fulfilled') status = s.value;
		else status = { available: false, reason: 'backend', message: `Backend error: ${s.reason}` };
		if (r.status === 'fulfilled') {
			readiness = r.value;
			// Pre-fill the form from the last declaration once, never overwrite the user's edits.
			filament ??= r.value.filament ?? printer.last_filament ?? null;
			nozzle ??= r.value.nozzle;
		}
	}
	onMount(() => {
		nozzle = printer.nozzles.length === 1 ? printer.nozzles[0] : null;
		void refresh();
		return poll(refresh, 5000);
	});

	// laser/CNC printers: which toolhead is declared (defaults to the one uckprint detects), and for CNC the bit
	const tools = $derived((printer.tools ?? ['fdm']) as ('fdm' | 'laser' | 'cnc')[]);
	const detected = $derived(
		(status?.available
			? (status as { toolhead?: { tool?: string } | null }).toolhead?.tool
			: null) as 'fdm' | 'laser' | 'cnc' | null | undefined
	);
	let tool = $state<'fdm' | 'laser' | 'cnc' | null>(null);
	const declTool = $derived(tool ?? (detected && tools.includes(detected) ? detected : 'fdm'));
	let bitType = $state<'flat' | 'ball' | 'v'>('flat');
	let bitDia = $state<number | null>(3.175);
	const canReady = $derived(
		clear && (declTool === 'fdm' ? !!filament && !!nozzle : declTool === 'laser' || !!bitDia)
	);

	async function markReady() {
		if (!canReady) return;
		busy = true;
		error = '';
		try {
			readiness = await operatorApi.setReadiness(
				printer.id,
				declTool === 'fdm'
					? { state: 'ready', filament: filament!, nozzle: nozzle! }
					: declTool === 'cnc'
						? { state: 'ready', tool: 'cnc', bit: { type: bitType, diameter_mm: bitDia! } }
						: { state: 'ready', tool: 'laser' }
			);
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
	const printing = $derived(
		!!status?.available && ['printing', 'pausing'].includes(status.state ?? '')
	);
	const paused = $derived(!!status?.available && status.state === 'paused');
	// an overprint job waits for the next colour (uckprint >= 0.7)
	const swap = $derived(status?.available ? (status.current_job.filament_swap ?? null) : null);
	/** connected and doing nothing: the only time the bed can be confirmed or the next job started */
	const idle = $derived(
		!!status?.available && status.connection === 'connected' && status.state === 'idle'
	);
	const badge = $derived.by(
		(): { text: string; intent: 'success' | 'warning' | 'primary' | 'danger' | 'neutral' } => {
			if (!status) return { text: '…', intent: 'neutral' };
			if (!status.available) return { text: 'Unreachable', intent: 'danger' };
			if (status.connection !== 'connected')
				return {
					text: status.connection === 'released' ? 'Released' : 'Offline',
					intent: 'danger'
				};
			if (printing)
				return { text: `Printing ${Math.round(status.progress.percent ?? 0)}%`, intent: 'primary' };
			if (paused) return { text: 'Paused', intent: 'warning' };
			if (idle)
				return ready ? { text: 'Ready', intent: 'success' } : { text: 'Idle', intent: 'neutral' };
			return { text: status.state, intent: 'warning' };
		}
	);

	async function act(action: 'pause' | 'resume' | 'cancel') {
		busy = true;
		try {
			await operatorApi.jobAction(printer.id, action);
			toasts.success(
				action === 'pause' ? 'Pausing…' : action === 'resume' ? 'Resuming…' : 'Cancelling…'
			);
			await refresh();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}
</script>

<Card padding="md" data-testid={`printer-${printer.id}`}>
	{#snippet header()}
		<div class="head">
			{#if link}
				<a class="name" href={`/printers/${printer.id}`}><strong>{printer.name}</strong></a>
			{:else}
				<strong>{printer.name}</strong>
			{/if}
			<Badge intent={badge.intent} data-testid="state-badge">{badge.text}</Badge>
		</div>
	{/snippet}

	{#if status?.available && status.camera_ids?.length}
		<section aria-label="Camera" class="camera">
			{#each status.camera_ids as cid (cid)}
				<CameraView id={cid} label={printer.name} />
			{/each}
			{#if status.light_supported}
				<div class="light-ctl">
					<CameraLight printerId={printer.id} light={status.light ?? null} onchange={refresh} />
				</div>
			{/if}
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
				<span class="k">File</span><span>
					{#if status.current_job.uckslice_job_id}
						<a href={`/jobs/${status.current_job.uckslice_job_id}`}>{status.current_job.file}</a>
					{:else}
						{status.current_job.file ?? 'none'}
					{/if}
				</span>
				<span class="k">Time left</span><span>{fmtTime(status.progress.time_left_s)}</span>
				<span class="k">Queue</span><span>
					{status.queue.length ?? 0} job{status.queue.length === 1 ? '' : 's'}{status.queue
						.blocked_reason
						? ` (${status.queue.blocked_reason.replaceAll('_', ' ')})`
						: ''}
				</span>
			</div>
			{#if swap && paused}
				<Callout
					intent="warning"
					title={`Load ${swap.color} (swap ${swap.index} of ${swap.count})`}
				>
					<p class="swap">
						Unload the filament, load {swap.color} and purge it with Extrude until it runs clean, then
						Resume.{link ? '' : ' Extrude is in Controls below.'}
					</p>
					<div class="row">
						{#if link}
							<Button size="sm" variant="tonal" href={`/printers/${printer.id}`}>Extrude…</Button>
						{/if}
						<Button
							intent="primary"
							icon="play"
							size="sm"
							disabled={busy}
							data-testid="swap-resume"
							onclick={() => act('resume')}
						>
							Resume
						</Button>
					</div>
				</Callout>
			{/if}
			{#if status.progress.percent != null || printing || paused}
				<div class="job">
					<span class="bar">
						<ProgressBar
							value={Math.round(status.progress.percent ?? 0)}
							label="Job progress"
							showValue
							size="sm"
						/>
					</span>
					{#if printing}
						<Button
							icon="pause"
							aria-label="Pause print"
							size="sm"
							variant="tonal"
							disabled={busy || status.state === 'pausing'}
							onclick={() => act('pause')}
						/>
					{:else if paused}
						<Button
							icon="play"
							aria-label="Resume print"
							size="sm"
							variant="tonal"
							disabled={busy}
							onclick={() => act('resume')}
						/>
					{/if}
					{#if printing || paused}
						<ConfirmPopover
							message={`Cancel the print on ${printer.name}?`}
							confirmLabel="Cancel print"
							intent="danger"
							onconfirm={() => act('cancel')}
						>
							{#snippet trigger(props)}
								<Button
									icon="stop"
									aria-label="Cancel print"
									size="sm"
									variant="tonal"
									intent="danger"
									disabled={busy}
									{...props}
								/>
							{/snippet}
						</ConfirmPopover>
					{/if}
				</div>
			{/if}
		{/if}
	</section>

	{#if status?.available}
		<section aria-label="Queue">
			<h3>Up next</h3>
			<QueueList
				printerId={printer.id}
				printerName={printer.name}
				{idle}
				items={queue}
				onchange={() => {
					void refresh();
					onchange();
				}}
			/>
		</section>
	{/if}

	{#each mine as r (r.id)}
		<p class="req">Operator request: {r.message || r.action}</p>
	{/each}

	{#if idle && readiness}
		<!-- only while idle: during a print uckprint already counts the bed as not clear for the next job -->
		<details class="readiness">
			<summary>
				{#if readiness.tool === 'cnc'}
					CNC: {readiness.bit
						? `${readiness.bit.type} bit ${readiness.bit.diameter_mm} mm`
						: 'no bit declared'}
				{:else if readiness.tool === 'laser'}
					Laser
				{:else}
					Loaded: {readiness.filament?.toUpperCase() ?? 'nothing declared'}{readiness.nozzle
						? ` · ${readiness.nozzle} mm`
						: ''}
				{/if} · {ready ? 'bed confirmed clear' : 'bed not confirmed'}
			</summary>
			<form
				class="form"
				onsubmit={(e) => {
					e.preventDefault();
					void markReady();
				}}
			>
				<p class="note">
					Only needed for jobs started from elsewhere (e.g. Claude): Print and Start next confirm
					this for you.
				</p>
				{#if tools.length > 1}
					<SegmentedControl
						label="Toolhead"
						size="sm"
						options={tools.map((t) => ({
							value: t,
							label: t === 'fdm' ? 'Print head' : t === 'cnc' ? 'CNC' : 'Laser'
						}))}
						value={declTool}
						onchange={(v) => (tool = v as 'fdm' | 'laser' | 'cnc')}
					/>
				{/if}
				<Checkbox
					label={declTool === 'fdm' ? 'Bed is clear' : 'Work area is clear and the origin is set'}
					bind:checked={clear}
				/>
				{#if declTool === 'fdm'}
					<Select
						label="Filament loaded"
						options={filaments.map((f) => ({ value: f, label: filamentLabel(f) }))}
						bind:value={filament}
					/>
					<Select
						label="Nozzle installed"
						options={printer.nozzles.map((n) => ({ value: n, label: `${n} mm` }))}
						bind:value={nozzle}
					/>
				{:else if declTool === 'cnc'}
					<p class="note">The bit fitted now: a job made for another bit won't start.</p>
					<div class="bit">
						<Select
							label="Bit"
							options={[
								{ value: 'flat', label: 'Flat end mill' },
								{ value: 'ball', label: 'Ball nose' },
								{ value: 'v', label: 'V bit' }
							]}
							value={bitType}
							onchange={(v: string | null) => (bitType = (v ?? 'flat') as 'flat' | 'ball' | 'v')}
						/>
						<NumberInput label="Diameter (mm)" min={0.1} max={25} step={0.1} bind:value={bitDia} />
					</div>
				{/if}
				{#if error}<p class="warn" role="alert">{error}</p>{/if}
				<div class="actions">
					<Button type="submit" intent="primary" disabled={busy || !canReady}>Mark ready</Button>
					<Button type="button" variant="minimal" disabled={busy || !ready} onclick={needsReset}>
						Not ready
					</Button>
				</div>
			</form>
		</details>
	{/if}
</Card>

<style>
	.swap {
		margin: 0 0 0.5rem;
	}
	.swap + .row {
		display: flex;
		gap: 0.5rem;
		justify-content: flex-end;
	}
	.camera {
		position: relative;
	}
	.bit {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: 0.5rem;
	}
	/* over the camera image's top-right corner */
	.light-ctl {
		position: absolute;
		top: 0.5rem;
		right: 0.5rem;
		background: color-mix(in srgb, var(--tr-surface, #fff) 85%, transparent);
		border-radius: 999px;
		padding: 0.125rem;
	}
	.job {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin-top: 0.5rem;
	}
	.job .bar {
		flex: 1;
	}
	a.name {
		color: inherit;
		text-decoration: none;
	}
	a.name:hover {
		text-decoration: underline;
	}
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
