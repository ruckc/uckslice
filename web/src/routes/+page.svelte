<script lang="ts">
	import {
		Badge,
		Button,
		Dialog,
		EditableText,
		EmptyState,
		Page,
		Panel,
		ProgressBar,
		toasts
	} from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import { catalogApi } from '../lib/catalog';
	import { jobsApi, type RecentPrint } from '../lib/jobs';
	import { operatorApi, poll, type PrinterInfo, type PrinterStatus } from '../lib/operator.svelte';

	/** The start page: what each printer is doing, and finished prints waiting for your verdict. */
	let printers = $state<PrinterInfo[]>([]);
	let status = $state<Record<string, PrinterStatus>>({});
	let pending = $state<RecentPrint[]>([]);
	let loaded = $state(false);
	let watching = $state<RecentPrint | null>(null);
	let watchOpen = $state(false);

	async function refresh() {
		await Promise.allSettled([
			...printers.map((p) => operatorApi.status(p.id).then((s) => (status[p.id] = s))),
			jobsApi.needsVerdict().then((r) => (pending = r))
		]);
		loaded = true;
	}
	onMount(() => {
		operatorApi
			.printers()
			.then((ps) => (printers = ps))
			.then(refresh)
			.catch(() => (loaded = true));
		return poll(refresh, 10000);
	});

	const name = (id: string) => printers.find((p) => p.id === id)?.name ?? id;
	const when = (p: RecentPrint) => {
		const t = p.ended_at ?? p.started_at;
		return t ? new Date(t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '';
	};
	const href = (p: RecentPrint) => (p.model_id ? `/models/${p.model_id}/details` : null);

	async function judge(
		p: RecentPrint,
		fields: { verdict?: 'success' | 'failure'; notes?: string }
	) {
		try {
			await catalogApi.judge(p.id, fields);
			if (fields.verdict) {
				pending = pending.filter((x) => x.id !== p.id);
				toasts.success(`${p.model_name ?? 'Print'}: ${fields.verdict}`);
			} else {
				p.notes = fields.notes ?? null;
			}
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}

	type Live = Extract<PrinterStatus, { available: true }>;
	const live = (s: PrinterStatus | undefined): Live | null => (s?.available ? s : null);
	const stateText = (s: Live) =>
		s.state === 'printing'
			? `Printing ${Math.round(s.progress.percent ?? 0)}%`
			: s.connection !== 'connected'
				? 'Offline'
				: s.state.charAt(0).toUpperCase() + s.state.slice(1);
	const stateIntent = (s: Live) =>
		s.state === 'printing'
			? 'primary'
			: s.connection !== 'connected' || s.state === 'error'
				? 'danger'
				: s.state === 'paused'
					? 'warning'
					: 'success';
	const left = (sec: number | null) =>
		sec == null
			? ''
			: sec >= 3600
				? `${Math.floor(sec / 3600)} h ${Math.round((sec % 3600) / 60)} min`
				: `${Math.round(sec / 60)} min`;
</script>

<Page title="Dashboard">
	<div class="grid">
		<Panel title="Printers">
			{#if !printers.length}
				<p class="muted">{loaded ? 'No printers.' : 'Loading…'}</p>
			{/if}
			<ul class="printers">
				{#each printers as p (p.id)}
					{@render printer(p, live(status[p.id]))}
				{/each}
			</ul>
		</Panel>

		<Panel
			title={`Needs your verdict (${pending.length})`}
			subtitle="Finished prints nobody has judged yet. Your verdict builds each model's track record."
		>
			{#if !pending.length}
				<EmptyState title={loaded ? 'All caught up' : 'Loading…'} />
			{:else}
				<ul class="verdicts">
					{#each pending as r (r.id)}
						<li data-testid="needs-verdict">
							<div class="what">
								<Badge intent={r.outcome === 'completed' ? 'success' : 'danger'}>{r.outcome}</Badge>
								{#if href(r)}<a href={href(r)}>{r.model_name ?? `Print ${r.id}`}</a>
								{:else}{r.model_name ?? `Print ${r.id}`}{/if}
								<small class="muted">
									{name(r.printer)}{r.filament ? ` · ${r.filament.toUpperCase()}` : ''} · {when(
										r
									)}{r.end_reason ? ` · ${r.end_reason}` : ''}
								</small>
							</div>
							<div class="act">
								{#if r.timelapse === 'ready'}
									<Button
										size="sm"
										variant="tonal"
										icon="play"
										aria-label="Watch timelapse"
										onclick={() => {
											watching = r;
											watchOpen = true;
										}}
									/>
								{/if}
								<Button
									size="sm"
									intent="success"
									variant="tonal"
									icon="tick"
									onclick={() => judge(r, { verdict: 'success' })}
								>
									Success
								</Button>
								<Button
									size="sm"
									intent="danger"
									variant="minimal"
									icon="cross"
									onclick={() => judge(r, { verdict: 'failure' })}
								>
									Failure
								</Button>
							</div>
							<EditableText
								label="Notes"
								placeholder="Add a note (e.g. one string on the chimney)"
								value={r.notes ?? ''}
								onconfirm={(v) => v !== (r.notes ?? '') && judge(r, { notes: v })}
							/>
						</li>
					{/each}
				</ul>
			{/if}
		</Panel>
	</div>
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
	</Dialog>
</Page>

{#snippet printer(p: PrinterInfo, s: Live | null)}
	<li>
		<div class="row">
			<a href={`/printers/${p.id}`}>{p.name}</a>
			{#if s}
				<Badge intent={stateIntent(s)}>{stateText(s)}</Badge>
			{:else}
				<Badge intent="neutral">{status[p.id] ? 'Unreachable' : '…'}</Badge>
			{/if}
		</div>
		{#if s?.state === 'printing' || s?.state === 'paused'}
			<small class="muted">
				{s.current_job.file ?? 'Printing'}{s.progress.time_left_s != null
					? ` · ${left(s.progress.time_left_s)} left`
					: ''}
			</small>
			<ProgressBar value={s.progress.percent ?? 0} aria-label={`${p.name} progress`} />
		{/if}
		{#if s?.queue.length}
			<small class="muted"><a href="/queue">{s.queue.length} waiting</a></small>
		{/if}
	</li>
{/snippet}

<style>
	.grid {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 2fr);
		gap: 1rem;
		align-items: start;
	}
	@media (max-width: 900px) {
		.grid {
			grid-template-columns: 1fr;
		}
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	.printers li,
	.verdicts li {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}
	.verdicts li + li {
		border-top: 1px solid var(--tr-outline-variant);
		padding-top: 0.75rem;
	}
	.row,
	.what,
	.act {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex-wrap: wrap;
	}
	.row {
		justify-content: space-between;
	}
	.muted {
		color: var(--tr-on-surface-variant);
	}
	.timelapse {
		width: 100%;
		max-height: 70vh;
		background: #000;
		border-radius: 4px;
	}
</style>
