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
			{#if job.brick_layers}<Badge>brick layers</Badge>{/if}
			<JobActions {job} {printers} onchange={load} ondeleted={() => goto('/jobs')} />
		</div>
		{#if job.status === 'done'}
			{#if gcode}
				<GcodeViewer text={gcode} />
			{:else}
				<Spinner />
			{/if}
		{:else if isActive(job)}
			<p>Slicing in progress ({job.status}). This page updates automatically.</p>
		{/if}
		<h3>Log</h3>
		<JobLog id={job.id} status={job.status} />
	{/if}
</Page>

<style>
	.head {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		align-items: center;
		margin-bottom: 1rem;
	}
</style>
