<script lang="ts">
	import { goto } from '$app/navigation';
	import { Button, ConfirmPopover, Dialog, MenuButton, toasts } from '@ruckc/truss-ui';
	import type { MenuEntry } from '@ruckc/truss-ui';
	import { isSending, jobsApi, type ApiJob } from '../jobs';

	/** A job's actions: Print on its printer (the default), everything else in the ⋯ menu. */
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
		/** offer View (lists of jobs; not on the job itself) */
		view?: boolean;
	} = $props();

	let busy = $state(false);
	let deleting = $state(false);

	const ready = $derived(job.status === 'done');
	const sending = $derived(isSending(job));
	const laser = $derived((job as ApiJob & { tool?: string }).tool === 'laser');
	const printerName = $derived(printers.find((p) => p.id === job.printer)?.name ?? job.printer);
	const viewHref = $derived(
		job.model_id ? `/models/${job.model_id}/jobs/${job.id}` : `/jobs/${job.id}`
	);
	const fileName = $derived(job.model_name.replace(/\.[^.]+$/, '') + '.gcode');

	async function print() {
		busy = true;
		try {
			await jobsApi.print(job.id);
			toasts.success(`Sent to ${printerName}; its progress shows on the job`);
			onchange?.();
			// in a list, open the job, where the print's progress (or why it stopped) is shown
			if (view) await goto(viewHref);
		} catch (e) {
			toasts.danger(`Print on ${printerName} failed: ${e instanceof Error ? e.message : e}`);
		} finally {
			busy = false;
		}
	}

	async function upload() {
		busy = true;
		try {
			await jobsApi.resend(job.id, job.printer);
			toasts.success(`Uploading to ${printerName}; it waits there until started`);
			onchange?.();
		} catch (e) {
			toasts.danger(`Upload to ${printerName} failed: ${e instanceof Error ? e.message : e}`);
		} finally {
			busy = false;
		}
	}

	function download() {
		const a = document.createElement('a');
		a.href = jobsApi.gcodeUrl(job.id);
		a.download = fileName;
		a.click();
	}

	async function remove() {
		deleting = false;
		try {
			await jobsApi.remove(job.id);
			toasts.success(`Job ${job.id} deleted`);
			ondeleted?.();
		} catch (e) {
			toasts.danger(`Delete failed: ${e instanceof Error ? e.message : e}`);
		}
	}

	const items = $derived<MenuEntry[]>([
		...(view ? [{ label: 'View', icon: 'eye' as const, href: viewHref }] : []),
		{
			label: 'Download G-code',
			icon: 'download',
			disabled: !ready,
			tooltip: ready ? undefined : 'G-code is not ready',
			onselect: download
		},
		...(laser
			? []
			: [
					{
						label: `Upload to ${printerName} without starting`,
						icon: 'upload' as const,
						disabled: !ready || busy || sending,
						tooltip: sending ? 'Upload in progress' : ready ? undefined : 'G-code is not ready',
						onselect: () => void upload()
					}
				]),
		{ divider: true },
		{
			label: 'Delete…',
			icon: 'trash',
			danger: true,
			disabled: job.status === 'slicing' || sending,
			tooltip:
				job.status === 'slicing' || sending
					? 'Wait for slicing or the upload to finish'
					: undefined,
			onselect: () => (deleting = true)
		}
	]);
</script>

<div class="actions">
	{#if !laser}
		<!-- G-code is made for one printer: it prints only there (slice again for another) -->
		<ConfirmPopover
			message={`Bed clear, ${job.filament.toUpperCase()} loaded and the ${job.nozzle} mm nozzle fitted on ${printerName}?`}
			confirmLabel="Print"
			onconfirm={print}
		>
			{#snippet trigger(props)}
				<!-- in a list the printer has its own column: icon only, its name is the tooltip -->
				{#if view}
					<Button
						size="sm"
						intent="primary"
						icon="print"
						aria-label={`Print on ${printerName}`}
						disabled={!ready || busy || sending}
						disabledReason={sending ? 'Upload in progress' : 'G-code is not ready'}
						{...props}
					/>
				{:else}
					<Button
						size="sm"
						intent="primary"
						icon="print"
						disabled={!ready || busy || sending}
						disabledReason={sending ? 'Upload in progress' : 'G-code is not ready'}
						{...props}
					>
						Print on {printerName}
					</Button>
				{/if}
			{/snippet}
		</ConfirmPopover>
	{/if}
	<MenuButton
		label={`More actions for job ${job.id}`}
		icon="more"
		iconOnly
		variant="minimal"
		size="sm"
		align="end"
		{items}
	/>
</div>

<Dialog bind:open={deleting} title={`Delete job ${job.id}?`} size="sm">
	<p>The job, its G-code and its log are deleted.</p>
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (deleting = false)}>Cancel</Button>
		<Button intent="danger" icon="trash" onclick={remove}>Delete</Button>
	{/snippet}
</Dialog>

<style>
	.actions {
		display: flex;
		gap: 0.25rem;
		align-items: center;
	}
</style>
