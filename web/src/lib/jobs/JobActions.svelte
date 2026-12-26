<script lang="ts">
	import { Button, ConfirmPopover, toasts } from '@ruckc/truss-ui';
	import { isSending, jobsApi, type ApiJob } from '../jobs';

	let {
		job,
		printers,
		onchange,
		ondeleted,
		view = true
	}: {
		job: ApiJob;
		printers: { id: string; name: string }[];
		onchange?: () => void;
		ondeleted?: () => void;
		/** show the View link (lists of jobs; not on the job itself) */
		view?: boolean;
	} = $props();

	let busy = $state(false);

	async function resend(pid: string, name: string) {
		busy = true;
		try {
			await jobsApi.resend(job.id, pid);
			toasts.success(`Upload to ${name} queued; it runs in the background`);
			onchange?.();
		} catch (e) {
			toasts.danger(`Send to ${name} failed: ${e instanceof Error ? e.message : e}`);
		} finally {
			busy = false;
		}
	}

	async function remove() {
		try {
			await jobsApi.remove(job.id);
			toasts.success(`Job ${job.id} deleted`);
			ondeleted?.();
		} catch (e) {
			toasts.danger(`Delete failed: ${e instanceof Error ? e.message : e}`);
		}
	}

	const ready = $derived(job.status === 'done');
	const sending = $derived(isSending(job));
	const printerName = $derived(printers.find((p) => p.id === job.printer)?.name ?? job.printer);
</script>

<div class="actions">
	{#if view}
		<Button
			size="sm"
			variant="minimal"
			href={job.model_id ? `/models/${job.model_id}/jobs/${job.id}` : `/jobs/${job.id}`}
		>
			View
		</Button>
	{/if}
	{#if ready}
		<Button
			size="sm"
			variant="minimal"
			href={jobsApi.gcodeUrl(job.id)}
			download={job.model_name.replace(/\.[^.]+$/, '') + '.gcode'}
		>
			Download
		</Button>
	{:else}
		<Button size="sm" variant="minimal" disabled disabledReason="G-code is not ready">
			Download
		</Button>
	{/if}
	<!-- G-code is made for one printer: it goes only there (slice again for another) -->
	<Button
		size="sm"
		variant="tonal"
		disabled={!ready || busy || sending}
		disabledReason={sending ? 'Upload in progress' : 'G-code is not ready'}
		onclick={() => resend(job.printer, printerName)}
	>
		Send to {printerName}
	</Button>
	<ConfirmPopover
		message={`Delete job ${job.id} and its files?`}
		confirmLabel="Delete"
		intent="danger"
		onconfirm={remove}
	>
		{#snippet trigger(props)}
			<Button
				size="sm"
				variant="minimal"
				intent="danger"
				disabled={job.status === 'slicing' || sending}
				disabledReason="Wait for slicing or the upload to finish"
				{...props}
			>
				Delete
			</Button>
		{/snippet}
	</ConfirmPopover>
</div>

<style>
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem;
		align-items: center;
	}
</style>
