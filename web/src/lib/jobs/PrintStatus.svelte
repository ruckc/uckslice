<script lang="ts">
	import { Button, Callout, ProgressBar, Spinner } from '@ruckc/truss-ui';
	import type { PrintStatus } from '../jobs';

	/** Where this job's print stands, in words: uploading, waiting (and why), printing, or how it ended (uckprint's
	 * error, e.g. a Klipper shutdown). The job panel polls the status and passes it in. */
	let { s }: { s: PrintStatus | null } = $props();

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
