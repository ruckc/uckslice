<script lang="ts">
	import {
		Breadcrumbs,
		Button,
		Callout,
		EmptyState,
		NumberInput,
		Page,
		Select,
		Switch,
		toasts
	} from '@ruckc/truss-ui';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import PlateView from '../../../../lib/plate/PlateView.svelte';
	import JobOverrides from '../../../../lib/settings/JobOverrides.svelte';
	import type { Values } from '../../../../lib/settings/catalog';
	import { api, type Printer, type Job } from '../../../../lib/api';
	import { benchmarksApi, type Benchmark } from '../../../../lib/benchmarks';
	import { catalogApi, fmtBytes, type ModelDetail } from '../../../../lib/catalog';

	/** The slicer works on one catalog model (/models/<id>/slice); each slice becomes a G-code version of it.
	 * A benchmark model (the catalog's Calibration folder) is sliced as a calibration run: its sweep instead of
	 * custom settings. */
	const modelId = $derived(page.params.id ?? '');
	let model = $state<ModelDetail | null>(null);
	let loadError = $state('');
	let printers = $state<Printer[]>([]);
	let printer = $state<string | null>(null);
	let nozzle = $state<number | null>(0.4);
	let filament = $state<string | null>('PLA');
	let brickLayers = $state(false);
	let overrides = $state<Values>({});
	let derivedProfile = $state<string | null>(null);
	let file = $state<File | null>(null);
	let job = $state<Job | null>(null);
	let busy = $state(false);
	let plate = $state<PlateView>();
	let bench = $state<Benchmark | null>(null);
	let params = $state<Record<string, number | null>>({});
	const bed = $derived(printers.find((p) => p.id === printer)?.bed ?? null);

	$effect(() => {
		const id = modelId;
		model = null;
		file = null;
		job = null;
		loadError = '';
		catalogApi
			.model(id)
			.then(async (m) => {
				model = m;
				file = await catalogApi.mesh(m); // STEP/AMF arrive as STL
			})
			.catch((e) => (loadError = e instanceof Error ? e.message : String(e)));
	});

	$effect(() => {
		api.printers().then((r) => {
			printers = r.data;
			printer ??= r.data[0]?.id ?? null;
		});
	});

	// benchmark models: the benchmark's parameters and defaults for this printer, nozzle and filament
	$effect(() => {
		const key = model?.benchmark;
		if (!key || !printer || nozzle === null || !filament) {
			bench = null;
			return;
		}
		benchmarksApi
			.list(printer, String(nozzle), filament.toLowerCase())
			.then((l) => {
				bench = l.find((b) => b.key === key) ?? null;
				params = { ...(bench?.defaults ?? {}) };
			})
			.catch((e) => toasts.danger(e instanceof Error ? e.message : String(e)));
	});

	// benchmark models: show what the run would slice (the first layer follows the printer's bed; sweeps change size)
	$effect(() => {
		const key = model?.benchmark;
		const b = bench;
		if (!key || !b || !printer || nozzle === null || !filament) return;
		const body = {
			printer,
			nozzle: String(nozzle),
			filament: filament.toLowerCase(),
			params: Object.fromEntries(
				Object.entries($state.snapshot(params)).filter(([, v]) => v !== null)
			) as Record<string, number>
		};
		const timer = setTimeout(() => {
			benchmarksApi
				.preview(key, body)
				.then((f) => (file = f))
				.catch(() => {
					/* bad parameters: the run reports them; keep the last preview */
				});
		}, 300);
		return () => clearTimeout(timer);
	});

	const printerOptions = $derived(printers.map((p) => ({ value: p.id, label: p.name })));
	const nozzleOptions = [0.2, 0.4, 0.6, 0.8].map((n) => ({ value: n, label: `${n} mm` }));
	const filamentOptions = ['PLA', 'PETG', 'ABS', 'ASA'].map((f) => ({ value: f, label: f }));
	const crumbs = $derived([
		{ label: 'Models', href: '/models' },
		...(model?.folder_path ?? []).map((f) => ({
			label: f.name,
			href: `/models/folders/${f.id}`
		})),
		{ label: model?.name ?? 'Model', href: `/models/${modelId}` },
		{ label: 'Slice', href: `/models/${modelId}/slice` }
	]);
	const sections = $derived.by(() => {
		const { start, end, step } = params;
		if (start == null || end == null || !step) return null;
		return Math.round(Math.abs(end - start) / step) + 1;
	});

	async function slice() {
		if (!file || !model || !printer || nozzle === null || !filament) return;
		busy = true;
		try {
			if (model.benchmark) {
				// the run generates the mesh for these parameters and this printer (what the plate shows)
				const p = Object.fromEntries(
					Object.entries(params).filter(([, v]) => v !== null)
				) as Record<string, number>;
				const j = await benchmarksApi.run(model.benchmark, {
					printer,
					nozzle: String(nozzle),
					filament: filament.toLowerCase(),
					params: p,
					placement: bench?.movable === false ? undefined : (plate?.placement() ?? undefined)
				});
				toasts.success(`Calibration run ${j.id} queued`);
				await goto(`/jobs/${j.id}`);
				return;
			}
			const upload = (await plate?.exportFile()) ?? file;
			const r = await api.createJob(upload, {
				printer,
				nozzle,
				filament,
				brickLayers,
				overrides: $state.snapshot(overrides),
				derivedProfile,
				modelId: model.id,
				placed: upload !== file
			});
			job = r.data;
			toasts.success(`Job ${r.data.id} queued${r.source === 'mock' ? ' (mock)' : ''}`);
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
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

<Page
	title={model ? `Slice ${model.name}` : 'Slice'}
	subtitle="Each slice becomes a G-code version of the catalog model"
>
	{#if loadError}
		<EmptyState title="Model not found" description={loadError}>
			{#snippet actions()}
				<Button href="/models">Back to the catalog</Button>
			{/snippet}
		</EmptyState>
	{:else}
		<Breadcrumbs items={crumbs} />
		<div class="layout">
			<form
				class="form"
				onsubmit={(e) => {
					e.preventDefault();
					slice();
				}}
			>
				{#if model}
					<p class="note">
						<a href={`/models/${model.id}`}>{model.name}</a> · {model.filename} · {fmtBytes(
							model.size_bytes
						)} · {model.versions} G-code version{model.versions === 1 ? '' : 's'}
					</p>
				{:else}
					<p class="note">Loading model…</p>
				{/if}
				<Select label="Printer" options={printerOptions} bind:value={printer} />
				<Select label="Nozzle" options={nozzleOptions} bind:value={nozzle} />
				<Select label="Filament" options={filamentOptions} bind:value={filament} />
				{#if model?.benchmark}
					<Callout intent="primary" title={`Calibration: ${bench?.name ?? model.benchmark}`}>
						{bench?.summary ?? ''} Slicing generates the model for these settings and applies the sweep;
						<a href="/calibrate">Calibrate</a> keeps what the prints found.
					</Callout>
					{#if bench?.note}<Callout intent="warning">{bench.note}</Callout>{/if}
					{#if bench?.params.length}
						<div class="params">
							{#each bench.params as prm (prm.key)}
								<NumberInput
									label={`${prm.label} (${prm.unit})`}
									min={prm.min}
									max={prm.max}
									step={prm.step}
									value={params[prm.key] ?? null}
									onchange={(v) => (params = { ...params, [prm.key]: v })}
								/>
							{/each}
						</div>
						<p class="note">{sections ?? '–'} sections</p>
					{/if}
				{:else}
					<Switch label="Brick layers" bind:checked={brickLayers} />
					<JobOverrides
						{printer}
						{nozzle}
						{filament}
						brick={brickLayers}
						bind:overrides
						bind:derivedId={derivedProfile}
					/>
				{/if}
				<div class="row">
					<Button
						type="submit"
						disabled={!file || busy}
						disabledReason={file ? undefined : 'Loading the model'}
					>
						Slice
					</Button>
					{#if !model?.benchmark}
						<Button
							variant="tonal"
							disabled={!job || busy}
							disabledReason={job ? undefined : 'Slice the model first'}
							onclick={send}
						>
							Send to printer
						</Button>
					{/if}
				</div>
				{#if job}
					<p class="note">
						<a href={`/jobs/${job.id}`}>Job {job.id}</a>: progress, preview and the G-code.
					</p>
				{/if}
				{#if !model?.benchmark}
					<p class="note">Send queues the file on hold in uckprint; it never starts the print.</p>
				{/if}
			</form>
			<PlateView
				bind:this={plate}
				{file}
				{bed}
				loading={!file}
				lockTilt={!!model?.benchmark}
				fixed={bench?.movable === false}
			/>
		</div>
	{/if}
</Page>

<style>
	.layout {
		display: grid;
		grid-template-columns: minmax(16rem, 22rem) minmax(0, 1fr);
		gap: 1.5rem;
		align-items: start;
		margin-top: 1rem;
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
	.params {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
	}
	.params > :global(*) {
		flex: 1 1 8rem;
		min-width: 0;
	}
	.note {
		margin: 0;
		opacity: 0.7;
		font-size: 0.85em;
	}
</style>
