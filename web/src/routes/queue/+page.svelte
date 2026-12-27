<script lang="ts">
	import { Badge, Button, Card, Dialog, Page, ProgressBar, toasts } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import PrintButton from '../../lib/jobs/PrintButton.svelte';
	import QueueList from '../../lib/jobs/QueueList.svelte';
	import { jobsApi, type RecentPrint } from '../../lib/jobs';
	import {
		operatorApi,
		poll,
		type PrinterInfo,
		type PrinterStatus,
		type QueueItem
	} from '../../lib/operator.svelte';

	/** The print queue: per printer what is printing now and what is waiting, then past prints to print again. */
	let printers = $state<PrinterInfo[]>([]);
	let status = $state<Record<string, PrinterStatus>>({});
	let queues = $state<Record<string, QueueItem[]>>({});
	let past = $state<RecentPrint[]>([]);
	let watching = $state<RecentPrint | null>(null);
	let watchOpen = $state(false);
	const watch = (r: RecentPrint) => {
		watching = r;
		watchOpen = true;
	};
	async function rerender(r: RecentPrint) {
		try {
			await jobsApi.renderTimelapse(r.id);
			toasts.success('Rendering the timelapse…');
			void refresh();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}

	async function refresh() {
		await Promise.allSettled([
			...printers.flatMap((p) => [
				operatorApi.status(p.id).then((s) => (status[p.id] = s)),
				operatorApi.queue(p.id).then((q) => (queues[p.id] = q))
			]),
			jobsApi.recentPrints(30).then((r) => (past = r))
		]);
	}
	onMount(() => {
		operatorApi
			.printers()
			.then((p) => {
				printers = p;
				return refresh();
			})
			.catch(() => {});
		return poll(refresh, 5000);
	});

	type Avail = Extract<PrinterStatus, { available: true }>;
	const liveOf = (id: string): Avail | null => {
		const s = status[id];
		return s?.available && live(s) ? s : null;
	};
	const name = (id: string) => printers.find((p) => p.id === id)?.name ?? id;
	const live = (s: PrinterStatus | undefined) =>
		s?.available
			? ['printing', 'pausing', 'paused', 'starting', 'cancelling'].includes(s.state)
			: false;
	const idle = (s: PrinterStatus | undefined) =>
		!!s?.available && s.connection === 'connected' && s.state === 'idle';
	const stateText = (s: PrinterStatus | undefined) =>
		!s ? '…' : !s.available ? 'Unreachable' : s.connection !== 'connected' ? 'Offline' : s.state;
	const outcomeIntent = (o: string) =>
		o === 'completed'
			? 'success'
			: o === 'failed'
				? 'danger'
				: o === 'printing'
					? 'primary'
					: 'warning';
	const when = (p: RecentPrint) => {
		const t = p.ended_at ?? p.started_at;
		return t ? new Date(t).toLocaleString() : '';
	};
	const jobHref = (p: RecentPrint) =>
		p.job_id ? (p.model_id ? `/models/${p.model_id}/jobs/${p.job_id}` : `/jobs/${p.job_id}`) : null;
	const fmtLeft = (sec: number | null) =>
		sec == null
			? ''
			: `${Math.floor(sec / 3600) ? `${Math.floor(sec / 3600)}h ` : ''}${Math.floor((sec % 3600) / 60)}m left`;
</script>

{#snippet now(p: PrinterInfo, s: Avail)}
	<p class="now">
		{#if s.current_job.uckslice_job_id}
			<a href={`/jobs/${s.current_job.uckslice_job_id}`}>{s.current_job.file}</a>
		{:else}
			{s.current_job.file ?? 'Printing'}
		{/if}
		<small>{fmtLeft(s.progress.time_left_s)}</small>
	</p>
	<ProgressBar
		value={Math.round(s.progress.percent ?? 0)}
		label={`${p.name} progress`}
		showValue
		size="sm"
	/>
	<Button size="sm" variant="minimal" icon="eye" href={`/printers/${p.id}`}>Watch</Button>
{/snippet}

<Page title="Queue">
	<div class="printers">
		{#each printers as p (p.id)}
			<Card padding="md">
				{#snippet header()}
					<div class="head">
						<a href={`/printers/${p.id}`}><strong>{p.name}</strong></a>
						<Badge
							intent={live(status[p.id]) ? 'primary' : idle(status[p.id]) ? 'success' : 'warning'}
						>
							{stateText(status[p.id])}
						</Badge>
					</div>
				{/snippet}
				<h3>Now</h3>
				{#if liveOf(p.id)}
					{@render now(p, liveOf(p.id)!)}
				{:else}
					<p class="muted">Not printing.</p>
				{/if}
				<h3>Up next</h3>
				<QueueList
					printerId={p.id}
					printerName={p.name}
					idle={idle(status[p.id])}
					items={queues[p.id] ?? []}
					onchange={refresh}
				/>
			</Card>
		{/each}
	</div>

	<h2>Past prints</h2>
	{#if past.length}
		<ul class="past">
			{#each past as r (r.id)}
				<li>
					<Badge intent={outcomeIntent(r.outcome)}>{r.outcome}</Badge>
					<span class="what">
						{#if jobHref(r)}<a href={jobHref(r)}>{r.model_name ?? `Job ${r.job_id}`}</a>
						{:else}{r.model_name ?? 'Unknown job'}{/if}
						<small>
							{name(r.printer)}{r.filament ? ` · ${r.filament.toUpperCase()} · ${r.nozzle} mm` : ''} ·
							{when(r)}{r.outcome === 'failed' && r.end_reason ? ` · ${r.end_reason}` : ''}
						</small>
					</span>
					{#if r.timelapse === 'ready'}
						<Button
							size="sm"
							variant="tonal"
							icon="play"
							aria-label="Watch timelapse"
							onclick={() => watch(r)}
						/>
					{:else if r.timelapse === 'rendering'}
						<small class="muted">Timelapse rendering…</small>
					{:else if r.timelapse?.startsWith('failed')}
						<Button
							size="sm"
							variant="minimal"
							icon="refresh"
							aria-label="Render timelapse again"
							tooltip={`Timelapse ${r.timelapse}. Render again`}
							onclick={() => rerender(r)}
						/>
					{/if}
					{#if r.job_id && r.job_status === 'done'}
						<PrintButton
							jobId={r.job_id}
							printerName={name(r.printer)}
							filament={r.filament}
							nozzle={r.nozzle}
							compact
							label="Print again"
							onchange={refresh}
						/>
					{/if}
				</li>
			{/each}
		</ul>
	{:else}
		<p class="muted">No prints yet.</p>
	{/if}
	<Dialog bind:open={watchOpen} title={`Timelapse: ${watching?.model_name ?? 'print'}`} size="lg">
		{#if watching && watchOpen}
			<video
				class="timelapse"
				src={jobsApi.timelapseUrl(watching.id)}
				controls
				autoplay
				muted
				loop
				playsinline
			></video>
		{/if}
		{#snippet footer()}
			{#if watching}
				<Button
					variant="tonal"
					icon="download"
					href={jobsApi.timelapseUrl(watching.id)}
					download={`${watching.model_name ?? 'print'}-timelapse.mp4`}
				>
					Download
				</Button>
			{/if}
		{/snippet}
	</Dialog>
</Page>

<style>
	.timelapse {
		width: 100%;
		max-height: 70vh;
		background: #000;
		border-radius: 4px;
	}
	.printers {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(min(100%, 24rem), 1fr));
		gap: 1rem;
		margin-bottom: 1.5rem;
	}
	.head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem;
	}
	h3 {
		margin: 0.75rem 0 0.25rem;
		font-size: 0.875rem;
	}
	.now {
		display: flex;
		justify-content: space-between;
		gap: 0.5rem;
		margin: 0 0 0.25rem;
	}
	.past {
		list-style: none;
		padding: 0;
		margin: 0;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	.past li {
		display: flex;
		align-items: center;
		gap: 0.75rem;
	}
	.what {
		flex: 1;
		display: flex;
		flex-direction: column;
		min-width: 0;
	}
	small,
	.muted {
		color: var(--tr-on-surface-variant);
	}
</style>
