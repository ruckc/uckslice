<script lang="ts">
	import { Button, FileUpload, Page, Select, Switch, toasts } from '@ruckc/truss-ui';
	import PlateView from '../lib/plate/PlateView.svelte';
	import JobOverrides from '../lib/settings/JobOverrides.svelte';
	import type { Values } from '../lib/settings/catalog';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { api, type Printer, type Job } from '../lib/api';
	import { catalogApi } from '../lib/catalog';

	let printers = $state<Printer[]>([]);
	let printer = $state<string | null>(null);
	let nozzle = $state<number | null>(0.4);
	let filament = $state<string | null>('PLA');
	let brickLayers = $state(false);
	let overrides = $state<Values>({});
	let derivedProfile = $state<string | null>(null);
	let file = $state<File | null>(null);
	/** the catalog model being sliced (?model=<id>); a new upload replaces it */
	let fromCatalog = $state<{ id: number; name: string } | null>(null);
	onMount(async () => {
		const id = page.url.searchParams.get('model');
		if (!id) return;
		try {
			const m = await catalogApi.model(id);
			file = await catalogApi.file(m);
			fromCatalog = { id: m.id, name: m.name };
		} catch (e) {
			toasts.danger(`Could not load model ${id}: ${e instanceof Error ? e.message : e}`);
		}
	});
	let job = $state<Job | null>(null);
	let busy = $state(false);
	let plate = $state<PlateView>();
	const bed = $derived(printers.find((p) => p.id === printer)?.bed ?? null);

	$effect(() => {
		api.printers().then((r) => {
			printers = r.data;
			printer ??= r.data[0]?.id ?? null;
		});
	});

	const printerOptions = $derived(printers.map((p) => ({ value: p.id, label: p.name })));
	const nozzleOptions = [0.2, 0.4, 0.6, 0.8].map((n) => ({ value: n, label: `${n} mm` }));
	const filamentOptions = ['PLA', 'PETG', 'ABS', 'ASA'].map((f) => ({ value: f, label: f }));

	async function slice() {
		if (!file || !printer || nozzle === null || !filament) return;
		busy = true;
		const upload = (await plate?.exportFile()) ?? file;
		try {
			const r = await api.createJob(upload, {
				printer,
				nozzle,
				filament,
				brickLayers,
				overrides: $state.snapshot(overrides),
				derivedProfile,
				modelId: fromCatalog?.id ?? null
			});
			job = r.data;
			toasts.success(`Job ${r.data.id} queued${r.source === 'mock' ? ' (mock)' : ''}`);
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
		busy = false;
	}

	async function send() {
		if (!job) return;
		busy = true;
		const r = await api.sendJob(job.id);
		busy = false;
		toasts.success(
			`Queued on hold in uckprint${r.source === 'mock' ? ' (mock)' : ''}; not started`
		);
	}
</script>

<Page title="Slice" subtitle="Slice a model and send it to a printer">
	<div class="layout">
		<form
			class="form"
			onsubmit={(e) => {
				e.preventDefault();
				slice();
			}}
		>
			<FileUpload
				label="Model"
				hint="STL or 3MF"
				accept=".stl,.3mf,.obj"
				onfiles={(f) => {
					file = f[0] ?? null;
					fromCatalog = null;
				}}
			/>
			{#if fromCatalog}
				<p class="note">
					From the catalog: <a href={`/models/${fromCatalog.id}`}>{fromCatalog.name}</a>. The slice
					becomes a new G-code version of it.
				</p>
			{:else}
				<p class="note">Every sliced model is added to the <a href="/models">catalog</a>.</p>
			{/if}
			<Select label="Printer" options={printerOptions} bind:value={printer} />
			<Select label="Nozzle" options={nozzleOptions} bind:value={nozzle} />
			<Select label="Filament" options={filamentOptions} bind:value={filament} />
			<Switch label="Brick layers" bind:checked={brickLayers} />
			<JobOverrides
				{printer}
				{nozzle}
				{filament}
				brick={brickLayers}
				bind:overrides
				bind:derivedId={derivedProfile}
			/>
			<div class="row">
				<Button
					type="submit"
					disabled={!file || busy}
					disabledReason={file ? undefined : 'Choose a model first'}
				>
					Slice
				</Button>
				<Button
					variant="tonal"
					disabled={!job || busy}
					disabledReason={job ? undefined : 'Slice a model first'}
					onclick={send}
				>
					Send to printer
				</Button>
			</div>
			<p class="note">Send queues the file on hold in uckprint; it never starts the print.</p>
		</form>
		<PlateView bind:this={plate} {file} {bed} />
	</div>
</Page>

<style>
	.layout {
		display: grid;
		grid-template-columns: minmax(16rem, 22rem) minmax(0, 1fr);
		gap: 1.5rem;
		align-items: start;
	}
	@media (max-width: 1000px) {
		.layout {
			grid-template-columns: 1fr;
		}
	}
	.form {
		display: grid;
		gap: 1rem;
		max-width: 32rem;
	}
	.row {
		display: flex;
		gap: 0.75rem;
	}
	.note {
		margin: 0;
		opacity: 0.7;
		font-size: 0.85rem;
	}
</style>
