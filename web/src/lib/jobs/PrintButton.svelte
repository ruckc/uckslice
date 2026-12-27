<script lang="ts">
	import { Button, Dialog, toasts } from '@ruckc/truss-ui';
	import { jobsApi, type PrintStatus } from '../jobs';

	/** The one Print button. What it does follows the printer, as the API reports it (print-status `action`):
	 * idle with nothing waiting → asks "bed clear, filament, nozzle?" and starts; busy or others waiting → adds the
	 * job to the printer's queue (nothing to confirm yet); already queued or printing → disabled, saying so.
	 * Without `status` (lists) it asks the API on click. */
	let {
		jobId,
		printerName,
		filament,
		nozzle,
		status = null,
		compact = false,
		label = null,
		onchange
	}: {
		jobId: number;
		printerName: string;
		filament: string | null;
		nozzle: string | null;
		status?: PrintStatus | null;
		/** icon only, the label as tooltip (rows) */
		compact?: boolean;
		/** e.g. "Print again" */
		label?: string | null;
		onchange?: () => void;
	} = $props();

	let busy = $state(false);
	let confirming = $state(false);
	/** shown in the dialog: this print will record a timelapse (global setting, printer supports it) */
	let recording = $state(false);

	const action = $derived(status?.action ?? 'print');
	const text = $derived(
		action === 'none'
			? (status?.action_reason ?? 'Not available')
			: action === 'queue'
				? `Add to ${printerName} queue`
				: (label ?? `Print on ${printerName}`)
	);

	async function go(confirm: boolean) {
		confirming = false;
		busy = true;
		try {
			const r = await jobsApi.print(jobId, confirm);
			toasts.success(r.message);
			onchange?.();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}

	async function click() {
		busy = true;
		let s: PrintStatus;
		try {
			s = await jobsApi.printStatus(jobId); // always fresh: the printer may have changed since the page loaded
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
			busy = false;
			return;
		}
		busy = false;
		recording = !!(s.timelapse_supported && s.timelapse_always);
		if (s.action === 'none') toasts.danger(s.action_reason ?? 'Not available right now');
		else if (s.action === 'print') confirming = true;
		else await go(false);
	}
</script>

{#if compact}
	<Button
		size="sm"
		intent="primary"
		variant={action === 'queue' ? 'tonal' : 'filled'}
		icon={action === 'queue' ? 'list' : 'print'}
		aria-label={text}
		disabled={busy || action === 'none'}
		onclick={click}
	/>
{:else}
	<Button
		size="sm"
		intent="primary"
		variant={action === 'queue' ? 'tonal' : 'filled'}
		icon={action === 'queue' ? 'list' : 'print'}
		disabled={busy || action === 'none'}
		onclick={click}
	>
		{text}
	</Button>
{/if}

<Dialog bind:open={confirming} title={`Start on ${printerName}?`} size="sm">
	<p>
		The bed is clear, {(filament ?? '').toUpperCase()} is loaded and the {nozzle} mm nozzle is fitted
		on {printerName}.
	</p>
	{#if recording}
		<p class="muted">A timelapse will be recorded (Timelapse every print is on).</p>
	{/if}
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (confirming = false)}>Cancel</Button>
		<Button intent="primary" icon="print" onclick={() => go(true)}>Print</Button>
	{/snippet}
</Dialog>

<style>
	.muted {
		color: var(--tr-on-surface-variant);
		font-size: 0.875rem;
	}
</style>
