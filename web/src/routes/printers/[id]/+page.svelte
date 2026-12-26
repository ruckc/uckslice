<script lang="ts">
	import { Breadcrumbs, Callout, Page } from '@ruckc/truss-ui';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import PrinterCard from '../../../lib/PrinterCard.svelte';
	import {
		operatorApi,
		poll,
		refreshOpenRequests,
		type OperatorRequest,
		type PrinterInfo
	} from '../../../lib/operator.svelte';

	/** One printer, where Print lands: live camera, state, temperatures, progress, pause/resume/cancel, readiness. */
	const id = $derived(page.params.id ?? '');
	let printers = $state<PrinterInfo[]>([]);
	let filaments = $state<string[]>([]);
	let requests = $state<OperatorRequest[]>([]);
	let loaded = $state(false);
	let error = $state('');
	const printer = $derived(printers.find((p) => p.id === id) ?? null);

	async function loadRequests() {
		const list = await refreshOpenRequests();
		if (list) requests = list;
	}
	onMount(() => {
		void (async () => {
			try {
				[printers, filaments] = await Promise.all([
					operatorApi.printers(),
					operatorApi.filaments()
				]);
			} catch (e) {
				error = e instanceof Error ? e.message : String(e);
			}
			loaded = true;
			await loadRequests();
		})();
		return poll(loadRequests);
	});
</script>

<Page title={printer?.name ?? 'Printer'}>
	<Breadcrumbs items={[{ label: 'Printers', href: '/printers' }, { label: printer?.name ?? id }]} />
	{#if error}
		<Callout intent="danger" title="Backend unreachable">{error}</Callout>
	{:else if loaded && !printer}
		<Callout intent="warning" title="Unknown printer">No printer named {id}.</Callout>
	{/if}
	{#if printer}
		<div class="one">
			<PrinterCard {printer} {filaments} {requests} onchange={loadRequests} link={false} />
		</div>
	{/if}
</Page>

<style>
	.one {
		max-width: 56rem;
	}
</style>
