<script lang="ts">
	import { Button, Checkbox, Dialog, toasts } from '@ruckc/truss-ui';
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
	/** printers with a timelapse macro get the dialog for queueing too, for the Timelapse choice */
	let dialogAction = $state<'print' | 'queue'>('print');
	let canTimelapse = $state(false);
	// the last choice, per printer, is the default next time
	const tlKey = $derived(`uckslice.timelapse.${printerName}`);
	let timelapse = $state(false);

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
		const tl = canTimelapse && timelapse;
		if (canTimelapse) localStorage.setItem(tlKey, tl ? '1' : '0');
		try {
			const r = await jobsApi.print(jobId, confirm, tl);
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
		canTimelapse = !!s.timelapse_supported;
		timelapse = canTimelapse && localStorage.getItem(tlKey) === '1';
		if (s.action === 'none') toasts.danger(s.action_reason ?? 'Not available right now');
		else if (s.action === 'print' || canTimelapse) {
			dialogAction = s.action;
			confirming = true;
		} else await go(false);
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

<Dialog
	bind:open={confirming}
	title={dialogAction === 'print' ? `Start on ${printerName}?` : `Add to ${printerName} queue`}
	size="sm"
>
	{#if dialogAction === 'print'}
		<p>
			The bed is clear, {(filament ?? '').toUpperCase()} is loaded and the {nozzle} mm nozzle is fitted
			on {printerName}.
		</p>
	{/if}
	{#if canTimelapse}
		<Checkbox
			label="Record a timelapse (parks the head out of view at each layer, about 3 s per layer)"
			bind:checked={timelapse}
		/>
	{/if}
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (confirming = false)}>Cancel</Button>
		{#if dialogAction === 'print'}
			<Button intent="primary" icon="print" onclick={() => go(true)}>Print</Button>
		{:else}
			<Button intent="primary" icon="list" onclick={() => go(false)}>Add to queue</Button>
		{/if}
	{/snippet}
</Dialog>
