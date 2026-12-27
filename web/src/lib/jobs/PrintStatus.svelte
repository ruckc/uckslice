<script lang="ts">
	import { Callout, Button, ProgressBar, Spinner } from '@ruckc/truss-ui';
	import { jobsApi, type ApiJob, type PrintStatus } from '../jobs';

	/** Where this job's print stands, in words, polled while it is on its way: uploading, waiting (and why), printing,
	 * or how it ended (uckprint's error, e.g. a Klipper homing failure). Links to the printer for the live camera. */
	let { job }: { job: ApiJob } = $props();

	const LIVE = [
		'uploading',
		'queued',
		'starting',
		'printing',
		'pausing',
		'paused',
		'cancelling',
		'unknown'
	];
	let s = $state<PrintStatus | null>(null);

	$effect(() => {
		// re-read when the job's upload changes (Print pressed, upload done), then poll while the print is live
		void job.send_status;
		void job.uckprint_job_id;
		const id = job.id;
		let stop = false;
		let timer: ReturnType<typeof setTimeout> | undefined;
		const tick = async () => {
			try {
				const r = await jobsApi.printStatus(id);
				if (stop) return;
				s = r;
				if (LIVE.includes(r.stage)) timer = setTimeout(tick, 3000);
			} catch {
				if (!stop) timer = setTimeout(tick, 10000);
			}
		};
		void tick();
		return () => {
			stop = true;
			clearTimeout(timer);
		};
	});

	const failed = $derived(s?.stage === 'failed' || s?.stage === 'upload_failed');
	const waiting = $derived(s?.stage === 'queued' && !!s.blocked_reason);
</script>

{#if s && s.stage !== 'none'}
	<section class="print" aria-label="Print" aria-live="polite">
		{#if failed}
			<Callout
				intent="danger"
				title={s.stage === 'upload_failed' ? 'Upload failed' : 'Print failed'}
			>
				{s.message}
			</Callout>
		{:else if s.stage === 'cancelled'}
			<Callout intent="warning" title="Print cancelled">{s.message}</Callout>
		{:else if waiting}
			<Callout intent="warning" title="Waiting to start">{s.message}</Callout>
		{:else if s.stage === 'completed'}
			<Callout intent="success" title="Print finished">{s.message}</Callout>
		{:else}
			<p class="line">
				{#if LIVE.includes(s.stage) && s.stage !== 'paused'}<Spinner
						size={16}
						label="Working"
					/>{/if}
				{s.message}
			</p>
			{#if s.progress?.percent != null}
				<ProgressBar
					value={Math.round(s.progress.percent)}
					label="Print progress"
					showValue
					size="sm"
				/>
			{/if}
		{/if}
		<Button size="sm" variant="minimal" icon="eye" href={s.status_url}>
			Watch on {s.printer_name}
		</Button>
	</section>
{/if}

<style>
	.print {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		align-items: flex-start;
	}
	.print > :global(*) {
		align-self: stretch;
	}
	.print > :global(a) {
		align-self: flex-start;
	}
	.line {
		display: flex;
		gap: 0.5rem;
		align-items: center;
		margin: 0;
	}
</style>
