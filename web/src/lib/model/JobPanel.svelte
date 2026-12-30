<script lang="ts">
	import { untrack } from 'svelte';
	import { Callout, Badge, Button, Spinner } from '@ruckc/truss-ui';
	import JobActions from '../jobs/JobActions.svelte';
	import JobLog from '../jobs/JobLog.svelte';
	import PrintStatus from '../jobs/PrintStatus.svelte';
	import { isActive, jobsApi, type ApiJob, type PrintStatus as PS } from '../jobs';
	import { BENCH_NAMES } from '../benchmarks';
	import { fmtDuration, type LaserRun } from '../laser';
	import type { CncRecord } from '../cnc';
	import type { OverprintRecord } from '../overprint';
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

	const cncRun = $derived(
		(job as ApiJob & { tool?: string }).tool === 'cnc'
			? ((job as ApiJob & { cnc?: CncRecord }).cnc ?? null)
			: null
	);
	const cncPart = $derived(
		cncRun?.sequence
			? ` · part ${cncRun.sequence.index + 1} of ${cncRun.sequence.count}` +
					(cncRun.sequence.label ? ` (${cncRun.sequence.label})` : '')
			: ''
	);
	const overprint = $derived(
		(job as ApiJob & { overprint?: OverprintRecord | null }).overprint ?? null
	);
	const laserRun = $derived(
		(job as ApiJob & { tool?: string }).tool === 'laser'
			? ((job as ApiJob & { laser?: LaserRun }).laser ?? null)
			: null
	);
	// the print's status and what Print does now; every 3 s while something is happening, else every 15 s (the printer
	// may finish another job, turning "Add to queue" into "Print")
	let ps = $state<PS | null>(null);
	const LIVE = ['uploading', 'queued', 'starting', 'printing', 'pausing', 'paused', 'cancelling'];
	async function loadStatus() {
		if (job.status !== 'done') return;
		try {
			ps = await jobsApi.printStatus(job.id);
		} catch {
			/* keep the last one */
		}
	}
	// the parent re-fetches the job (a new object each time): reload only when what matters changes
	const key = $derived(`${job.id}:${job.status}:${job.send_status}:${job.uckprint_job_id}`);
	let shownFor = $state(0);
	$effect(() => {
		void key;
		untrack(() => {
			if (job.id !== shownFor) {
				shownFor = job.id;
				ps = null;
			}
			void loadStatus();
		});
	});
	$effect(() => {
		if (job.status !== 'done') return;
		const t = setInterval(() => void loadStatus(), ps && LIVE.includes(ps.stage) ? 3000 : 15000);
		return () => clearInterval(t);
	});
	function changed() {
		void loadStatus();
		onchange?.();
	}
	const printerName = (pid: string) => printers.find((p) => p.id === pid)?.name ?? pid;
	const statusIntent = $derived(
		job.status === 'done' ? 'success' : job.status === 'failed' ? 'danger' : 'primary'
	);
</script>

<section class="job" aria-label={`Job ${job.id}`}>
	<div class="head">
		<strong>
			{cncRun ? 'CNC job' : laserRun ? 'Laser job' : overprint ? 'Overprint' : 'Slice'}
			{job.id}
		</strong>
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
		{printerName(job.printer)}{laserRun || cncRun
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
	{#if overprint?.colours}
		<div class="plan" data-testid="overprint-plan">
			<p>
				Colours in order: {overprint.colours
					.map((c) => `${c.part} (${c.filament.toUpperCase()})`)
					.join(' → ')}{overprint.toolhead.duct ? '' : ' · duct off'}
			</p>
			<p class="muted">
				{overprint.colours.length - 1} filament swap{overprint.colours.length === 2 ? '' : 's'}: the
				printer parks above the part and pauses; load the next colour, purge it with Extrude, then
				Resume.{overprint.dropped.length
					? ` ${overprint.dropped.length} colliding piece${overprint.dropped.length === 1 ? ' is' : 's are'} left out: print them separately and glue them in place.`
					: ''}
			</p>
			{#if overprint.phases}
				<ul>
					{#each overprint.phases as ph (ph.part)}
						<li>
							{ph.part}: {ph.layers} layers{ph.lifted_travels
								? `, ${ph.lifted_travels} travels lifted over the part`
								: ''}{ph.min_clearance_mm != null
								? `, least clearance ${ph.min_clearance_mm.toFixed(2)} mm`
								: ''}
						</li>
					{/each}
				</ul>
			{/if}
		</div>
	{/if}
	{#if cncRun}
		<p class="muted" data-testid="cnc-run">
			{cncRun.bit.type} bit {cncRun.bit.diameter_mm} mm · {cncRun.spindle_rpm} rpm · {cncRun.material}
			· stock {cncRun.stock_mm.x} × {cncRun.stock_mm.y} × {cncRun.stock_mm.z} mm{cncPart} · about
			{fmtDuration(cncRun.estimated_time_s ?? cncRun.analysis.estimated_s)}
		</p>
		<p class="muted">
			Z0 is the top of the stock, with the origin at its {cncRun.origin === 'stock-top-center'
				? 'centre'
				: 'front-left corner'}. Fit the bit, set X/Y there, touch off Z and declare the bit before
			releasing it.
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
		<PrintStatus s={ps} />
	{:else if job.send_status === 'queued' || job.send_status === 'sending'}
		<p class="progress"><Spinner size={16} label="Uploading" /> Uploading to the printer…</p>
	{/if}
	<JobActions {job} {printers} view={false} status={ps} onchange={changed} {ondeleted} />
	<p class="muted">
		If the printer is free, Print asks you to confirm the bed is clear and the filament and nozzle,
		then starts. If it's busy, it adds the job to the printer's queue.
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
	.bench p,
	.plan p {
		margin: 0;
	}
	.plan ul {
		margin: 0.2rem 0 0;
		padding-left: 1.1rem;
		font-size: 0.85em;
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
