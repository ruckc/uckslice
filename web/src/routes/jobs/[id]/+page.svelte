<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { Alert, Badge, Page, Spinner } from '@ruckc/truss-ui';
	import GcodeViewer from '../../../lib/gcode/GcodeViewer.svelte';
	import JobActions from '../../../lib/jobs/JobActions.svelte';
	import JobLog from '../../../lib/jobs/JobLog.svelte';
	import { isActive, jobsApi, type ApiJob } from '../../../lib/jobs';
	import { BENCH_NAMES } from '../../../lib/benchmarks';
	import LaserPathView from '../../../lib/LaserPathView.svelte';
	import PlateView from '../../../lib/plate/PlateView.svelte';
	import { fmtDuration, gcodeSegments, type LaserRun } from '../../../lib/laser';

	const id = $derived(page.params.id ?? '');
	let job = $state<ApiJob | null>(null);
	let printers = $state<
		{ id: string; name: string; bed?: import('../../../lib/plate/scene').Bed }[]
	>([]);
	let gcode = $state<string | null>(null);
	// the model on the bed until the G-code is ready (queued, slicing, failed)
	let modelFile = $state<File | null>(null);
	let modelFailed = $state(false);
	let modelKey = '';
	const showModel = $derived(
		!!job && job.status !== 'done' && (job as ApiJob & { tool?: string }).tool !== 'laser'
	);
	const jobBed = $derived(printers.find((p) => p.id === job?.printer)?.bed ?? null);
	$effect(() => {
		const j = job;
		if (!j || !showModel) return;
		const key = String(j.id);
		if (modelKey === key) return;
		modelKey = key;
		jobsApi
			.model(j.id, j.model_name)
			.then((f) => (modelFile = f))
			.catch(() => {
				modelFile = null;
				modelFailed = true;
			});
	});
	// laser jobs (tool=laser): jobs.laser
	const laserRun = $derived(
		job && (job as ApiJob & { tool?: string }).tool === 'laser'
			? ((job as ApiJob & { laser?: LaserRun }).laser ?? null)
			: null
	);
	let error = $state('');

	async function load() {
		try {
			job = await jobsApi.get(id);
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}

	$effect(() => {
		void id;
		gcode = null;
		load();
		jobsApi
			.printers()
			.then((p) => (printers = p))
			.catch(() => {});
	});

	$effect(() => {
		if (!job || !isActive(job)) return;
		const t = setInterval(load, 2000);
		return () => clearInterval(t);
	});

	$effect(() => {
		if (job?.status === 'done' && gcode === null) {
			jobsApi
				.gcode(id)
				.then((t) => (gcode = t))
				.catch((e) => (error = `Could not load G-code: ${e.message}`));
		}
	});
</script>

<Page
	title={job ? `Job ${job.id}: ${job.model_name}` : `Job ${id}`}
	subtitle="G-code layer preview"
>
	{#if error}<Alert intent="danger" title="Error">{error}</Alert>{/if}
	{#if job}
		<div class="head">
			<Badge
				intent={job.status === 'done' ? 'success' : job.status === 'failed' ? 'danger' : 'primary'}
			>
				{job.status}
			</Badge>
			{#if job.send_status}
				<Badge
					intent={job.send_status === 'sent'
						? 'success'
						: job.send_status === 'failed'
							? 'danger'
							: 'primary'}
				>
					upload {job.send_status}
				</Badge>
			{/if}
			{#if job.brick_layers}<Badge>brick layers</Badge>{/if}
			{#if laserRun}<Badge intent="warning">laser</Badge>{/if}
			{#if job.model_id}<a href={`/models/${job.model_id}`}>catalog model</a>{/if}
			{#if job.slicer_version}<span class="muted">{job.slicer_version}</span>{/if}
			<JobActions {job} {printers} onchange={load} ondeleted={() => goto('/jobs')} />
		</div>
		{#if laserRun}
			<section class="bench" aria-label="Laser job">
				<h2>Laser: {laserRun.preset?.name ?? 'custom settings'}</h2>
				<p>
					{laserRun.mode === 'vector' ? 'Vector' : 'Raster'} · power {laserRun.params.power_pct} % · {laserRun
						.params.speed} mm/min · {laserRun.params.passes} pass{laserRun.params.passes === 1
						? ''
						: 'es'}{laserRun.laser_w ? ` · ${laserRun.laser_w} W module` : ''} · size {laserRun.summary.size_mm[0].toFixed(
						1
					)} × {laserRun.summary.size_mm[1].toFixed(1)} mm · about {fmtDuration(
						laserRun.summary.estimated_s
					)}
				</p>
				<p class="muted">
					Placed with the design's {laserRun.anchor === 'center' ? 'center' : 'bottom-left corner'} on
					the work origin: set the origin and the focus at the machine before releasing it.
				</p>
			</section>
		{/if}
		{#if job.benchmark}
			<section class="bench" aria-label="Calibration run">
				<h2>Calibration: {BENCH_NAMES[job.benchmark.key] ?? job.benchmark.key}</h2>
				{#if job.benchmark.sections.length}
					<table>
						<thead><tr><th>Part of the print</th><th>Value</th></tr></thead>
						<tbody>
							{#each job.benchmark.sections as s (s.where)}
								<tr><td>{s.where}</td><td>{s.label}</td></tr>
							{/each}
						</tbody>
					</table>
				{/if}
				<p class="muted">
					After printing, record the best part on the
					<a href={`/models/${job.model_id}`}>model page</a> (Prints, “Best”).
				</p>
			</section>
		{/if}
		{#if job.send_status === 'failed' && job.send_error}
			<Alert intent="danger" title="Upload to printer failed">{job.send_error}</Alert>
		{:else if job.send_status === 'queued' || job.send_status === 'sending'}
			<p>Uploading G-code to the printer ({job.send_status}). This page updates automatically.</p>
		{/if}
		{#if job.status === 'done'}
			{#if gcode}
				{#if laserRun}
					<LaserPathView segments={gcodeSegments(gcode)} />
				{:else}
					<GcodeViewer text={gcode} />
				{/if}
			{:else}
				<Spinner />
			{/if}
		{:else if job.status === 'queued' || job.status === 'slicing'}
			<p>Slicing in progress ({job.status}). This page updates automatically.</p>
		{/if}
		{#if showModel && !modelFailed}
			<PlateView
				file={modelFile}
				loading={!modelFile}
				bed={jobBed}
				fixed
				asPlaced={!!(job as ApiJob & { placed?: boolean }).placed}
			/>
		{/if}
		<h3>Log</h3>
		<JobLog id={job.id} status={job.status} />
	{/if}
</Page>

<style>
	.bench table {
		border-collapse: collapse;
		margin: 0.5rem 0;
	}
	.bench th,
	.bench td {
		text-align: left;
		padding: 0.2rem 1rem 0.2rem 0;
		border-bottom: 1px solid var(--tr-border, #ddd);
	}
	.bench h2 {
		font-size: 1rem;
		margin: 1rem 0 0.25rem;
	}
	.muted {
		opacity: 0.7;
		font-size: 0.85em;
	}
	.head {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		align-items: center;
		margin-bottom: 1rem;
	}
</style>
