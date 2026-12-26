<script lang="ts">
	import { Button, Callout, EmptyState, Page, Panel, toasts } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import PrinterCard from '../../lib/PrinterCard.svelte';
	import {
		operatorApi,
		poll,
		refreshOpenRequests,
		type Firmware,
		type OperatorRequest,
		type PrinterInfo
	} from '../../lib/operator.svelte';

	let printers = $state<PrinterInfo[]>([]);
	let filaments = $state<string[]>([]);
	let requests = $state<OperatorRequest[]>([]);
	let firmware = $state<Firmware[]>([]);
	let loaded = $state(false);
	let error = $state('');

	const nameOf = (id: string) => printers.find((p) => p.id === id)?.name ?? id;
	const ACTION: Record<string, string> = {
		clear_bed: 'Clear the bed',
		change_filament: 'Change filament',
		change_nozzle: 'Change nozzle',
		other: 'Other'
	};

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
			// uckprint builds the images; without uckprint (or with none built) the section stays hidden
			operatorApi
				.firmware()
				.then((f) => (firmware = f))
				.catch(() => {});
			await loadRequests();
		})();
		return poll(loadRequests);
	});

	async function resolve(id: number) {
		try {
			await operatorApi.resolve(id);
			await loadRequests();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}
</script>

<Page title="Printers" subtitle="Reset machines and confirm they are ready for the model to print">
	<Callout intent="primary" title="You are the machine reset">
		The model drives slicing and starting prints, but only a person can physically reset a printer.
		Clear the bed, load the filament and fit the nozzle, then mark it ready here. Until you do, the
		model's <code>start_print</code> is refused. Every print start or end flips the printer back to “Needs
		reset”.
	</Callout>

	{#if error}
		<Callout intent="danger" title="Backend unreachable">{error}</Callout>
	{/if}

	<Panel
		title={`Operator requests (${requests.length})`}
		subtitle="Things the model has asked you to do"
	>
		{#if requests.length === 0}
			<p data-testid="no-requests">No open requests.</p>
		{:else}
			<ul class="requests" data-testid="requests">
				{#each requests as r (r.id)}
					<li>
						<span>
							<strong>{nameOf(r.printer_id)}:</strong>
							{r.message || ACTION[r.action] || r.action}
							<small>({ACTION[r.action] ?? r.action})</small>
						</span>
						<Button size="sm" onclick={() => resolve(r.id)}>Resolve</Button>
					</li>
				{/each}
			</ul>
		{/if}
	</Panel>

	{#if loaded && printers.length === 0 && !error}
		<EmptyState title="No printers configured" />
	{/if}
	<div class="cards">
		{#each printers as p (p.id)}
			<PrinterCard printer={p} {filaments} {requests} onchange={loadRequests} />
		{/each}
	</div>

	{#if firmware.length}
		<Panel title="Firmware" subtitle="Built by uckprint for the printer it drives">
			<ul class="firmware" data-testid="firmware">
				{#each firmware as f (f.name)}
					<li>
						<div class="fw-head">
							<span>
								<strong>{f.printer ? nameOf(f.printer) : f.name}</strong>
								{f.description}
								{#if f.klipper_version}<small>Klipper {f.klipper_version}</small>{/if}
							</span>
							<span class="fw-links">
								<a href={f.config_url} download>Build config</a>
								<a class="primary" href={f.download_url} download="firmware.bin">
									Download firmware.bin{f.size_bytes
										? ` (${Math.round(f.size_bytes / 1024)} KiB)`
										: ''}
								</a>
							</span>
						</div>
						{#if f.sha256}
							<p class="sha">SHA-256 <code>{f.sha256}</code></p>
						{/if}
						<p class="how">
							Check the hash of the download, copy <code>firmware.bin</code> to the root of a FAT32
							SD card, put the card in the printer's board and power-cycle it. When it worked, the
							file on the card is renamed <code>FIRMWARE.CUR</code>.
						</p>
					</li>
				{/each}
			</ul>
		</Panel>
	{/if}
</Page>

<style>
	.cards {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(22rem, 1fr));
		gap: 1rem;
		margin-top: 1rem;
		align-items: start;
	}
	.firmware {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}
	.fw-head {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		flex-wrap: wrap;
		gap: 0.5rem 1rem;
	}
	.fw-links {
		display: flex;
		gap: 1rem;
		align-items: baseline;
	}
	.fw-links .primary {
		font-weight: 600;
	}
	.sha,
	.how {
		margin: 0.35rem 0 0;
		font-size: 0.875rem;
		color: var(--tr-on-surface-variant);
	}
	.sha code {
		word-break: break-all;
	}
	.requests {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	.requests li {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 1rem;
	}
</style>
