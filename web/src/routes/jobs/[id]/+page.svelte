<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { Callout, Page, Spinner } from '@ruckc/truss-ui';
	import GcodeViewer from '../../../lib/gcode/GcodeViewer.svelte';
	import LaserPathView from '../../../lib/LaserPathView.svelte';
	import JobPanel from '../../../lib/model/JobPanel.svelte';
	import { isActive, jobsApi, type ApiJob } from '../../../lib/jobs';
	import { gcodeSegments } from '../../../lib/laser';

	/** /jobs/<id> (the Jobs list, uckprint's links back): a job of a catalog model opens on its model's page
	 * (/models/<model>/jobs/<id>). Jobs from before the catalog have no model, and are shown here. */
	const id = $derived(page.params.id ?? '');
	let job = $state<ApiJob | null>(null);
	let printers = $state<{ id: string; name: string }[]>([]);
	let gcode = $state<string | null>(null);
	let error = $state('');

	async function load() {
		try {
			const j = await jobsApi.get(id);
			if (j.model_id !== null) {
				await goto(`/models/${j.model_id}/jobs/${j.id}`, { replaceState: true });
				return;
			}
			job = j;
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}
	$effect(() => {
		void id;
		gcode = null;
		void load();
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
				.catch((e) => (error = `Could not load the G-code: ${e.message}`));
		}
	});
	const laser = $derived((job as (ApiJob & { tool?: string }) | null)?.tool === 'laser');
</script>

<Page title={job ? `Job ${job.id}: ${job.model_name}` : `Job ${id}`}>
	{#if error}<Callout intent="danger" title="Error">{error}</Callout>{/if}
	{#if job}
		<div class="job">
			<JobPanel {job} {printers} onchange={load} ondeleted={() => goto('/queue')} />
			{#if job.status === 'done'}
				{#if gcode}
					{#if laser}
						<LaserPathView segments={gcodeSegments(gcode)} />
					{:else}
						<GcodeViewer text={gcode} />
					{/if}
				{:else}
					<Spinner size={48} label="Loading the G-code" />
				{/if}
			{/if}
		</div>
	{:else if !error}
		<Spinner size={48} label="Loading the job" />
	{/if}
</Page>

<style>
	.job {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}
</style>
