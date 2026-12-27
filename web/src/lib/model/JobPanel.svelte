<script lang="ts">
	import { Callout, Badge, Button, Spinner } from '@ruckc/truss-ui';
	import JobActions from '../jobs/JobActions.svelte';
	import JobLog from '../jobs/JobLog.svelte';
	import PrintStatus from '../jobs/PrintStatus.svelte';
	import { isActive, type ApiJob } from '../jobs';
	import { BENCH_NAMES } from '../benchmarks';
	import { fmtDuration, type LaserRun } from '../laser';
	import { fmtTime } from '../catalog';

	/** One slice (or laser job) of a model, shown in the model's workspace: status, what it was made with, sending it
	 * to a printer, the slicer log. The G-code itself is drawn by the workspace's view. */
	let {
		job,
		printers,
		onchange,
		onclose,
		ondeleted
	}: {
		job: ApiJob;
		printers: { id: string; name: string }[];
		onchange?: () => void;
		/** leave the job (back to a new slice); omitted where there is nothing to go back to */
		onclose?: () => void;
		ondeleted?: () => void;
	} = $props();

	const laserRun = $derived(
		(job as ApiJob & { tool?: string }).tool === 'laser'
			? ((job as ApiJob & { laser?: LaserRun }).laser ?? null)
			: null
	);
	const printerName = (pid: string) => printers.find((p) => p.id === pid)?.name ?? pid;
	const statusIntent = $derived(
		job.status === 'done' ? 'success' : job.status === 'failed' ? 'danger' : 'primary'
	);
</script>

<section class="job" aria-label={`Job ${job.id}`}>
	<div class="head">
		<strong>{laserRun ? 'Laser job' : 'Slice'} {job.id}</strong>
		<Badge intent={statusIntent}>{job.status}</Badge>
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
		{#if onclose}
			<span class="grow"></span>
			<Button size="sm" variant="minimal" onclick={onclose}>New slice</Button>
		{/if}
	</div>
	<p class="muted">
		{printerName(job.printer)}{laserRun
			? ''
			: ` · ${job.nozzle} mm · ${job.filament.toUpperCase()}`} ·
		{fmtTime(job.created_at)}{job.slicer_version ? ` · ${job.slicer_version}` : ''}
	</p>
	{#if isActive(job) && job.status !== 'done'}
		<p class="progress"><Spinner size={16} label="Slicing" /> Slicing ({job.status})…</p>
	{/if}
	{#if job.status === 'failed' && job.error}
		<Callout intent="danger" title="Slicing failed">{job.error}</Callout>
	{/if}
	{#if laserRun}
		<p class="muted">
			{laserRun.preset?.name ?? 'Custom settings'} · {laserRun.mode === 'vector'
				? 'vector'
				: 'raster'} · power {laserRun.params.power_pct} % · {laserRun.params.speed} mm/min · {laserRun
				.params.passes} pass{laserRun.params.passes === 1 ? '' : 'es'}{laserRun.laser_w
				? ` · ${laserRun.laser_w} W module`
				: ''} · {laserRun.summary.size_mm[0].toFixed(1)} × {laserRun.summary.size_mm[1].toFixed(1)} mm
			· about {fmtDuration(laserRun.summary.estimated_s)}
		</p>
		<p class="muted">
			Placed with the design's {laserRun.anchor === 'center' ? 'center' : 'bottom-left corner'} on the
			work origin: set the origin and the focus at the machine before releasing it.
		</p>
	{/if}
	{#if job.benchmark?.key}
		<div class="bench">
			<p>Calibration: {BENCH_NAMES[job.benchmark.key] ?? job.benchmark.key}</p>
			{#if job.benchmark.sections?.length}
				<table>
					<thead><tr><th>Part of the print</th><th>Value</th></tr></thead>
					<tbody>
						{#each job.benchmark.sections as s (s.where)}
							<tr><td>{s.where}</td><td>{s.label}</td></tr>
						{/each}
					</tbody>
				</table>
			{/if}
			<p class="muted">After printing, record the best part under Details → Prints (“Best”).</p>
		</div>
	{/if}
	{#if job.status === 'done'}
		<PrintStatus {job} />
	{:else if job.send_status === 'queued' || job.send_status === 'sending'}
		<p class="progress"><Spinner size={16} label="Uploading" /> Uploading to the printer…</p>
	{/if}
	<JobActions {job} {printers} view={false} {onchange} {ondeleted} />
	<p class="muted">
		Print asks you to confirm the bed is clear and the filament and nozzle are right, then starts it
		and shows its progress here, or why it stopped.
	</p>
	<details>
		<summary>Slicer log</summary>
		<JobLog id={job.id} status={job.status} />
	</details>
</section>

<style>
	.job {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		padding: 0.75rem;
		border: 1px solid var(--tr-outline-variant, #d0d5dd);
		border-radius: 0.5rem;
	}
	.head {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		align-items: center;
	}
	.grow {
		flex: 1;
	}
	.progress {
		display: flex;
		gap: 0.5rem;
		align-items: center;
		margin: 0;
	}
	.bench p {
		margin: 0;
	}
	.bench table {
		border-collapse: collapse;
		margin: 0.25rem 0;
		font-size: 0.9em;
	}
	.bench th,
	.bench td {
		text-align: left;
		padding: 0.15rem 1rem 0.15rem 0;
		border-bottom: 1px solid var(--tr-outline-variant, #ddd);
	}
	.muted {
		margin: 0;
		opacity: 0.7;
		font-size: 0.85em;
	}
	summary {
		cursor: pointer;
		font-size: 0.9em;
	}
</style>
