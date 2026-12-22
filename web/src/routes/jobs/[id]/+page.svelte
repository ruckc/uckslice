<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { Alert, Badge, Page, Spinner } from '@ruckc/truss-ui';
	import GcodeViewer from '../../../lib/gcode/GcodeViewer.svelte';
	import JobActions from '../../../lib/jobs/JobActions.svelte';
	import JobLog from '../../../lib/jobs/JobLog.svelte';
	import { isActive, jobsApi, type ApiJob } from '../../../lib/jobs';

	const id = $derived(page.params.id ?? '');
	let job = $state<ApiJob | null>(null);
	let printers = $state<{ id: string; name: string }[]>([]);
	let gcode = $state<string | null>(null);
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
			{#if job.model_id}<a href={`/models/${job.model_id}`}>catalog model</a>{/if}
			{#if job.slicer_version}<span class="muted">{job.slicer_version}</span>{/if}
			<JobActions {job} {printers} onchange={load} ondeleted={() => goto('/jobs')} />
		</div>
		{#if job.send_status === 'failed' && job.send_error}
			<Alert intent="danger" title="Upload to printer failed">{job.send_error}</Alert>
		{:else if job.send_status === 'queued' || job.send_status === 'sending'}
			<p>Uploading G-code to the printer ({job.send_status}). This page updates automatically.</p>
		{/if}
		{#if job.status === 'done'}
			{#if gcode}
				<GcodeViewer text={gcode} />
			{:else}
				<Spinner />
			{/if}
		{:else if job.status === 'queued' || job.status === 'slicing'}
			<p>Slicing in progress ({job.status}). This page updates automatically.</p>
		{/if}
		<h3>Log</h3>
		<JobLog id={job.id} status={job.status} />
	{/if}
</Page>

<style>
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
