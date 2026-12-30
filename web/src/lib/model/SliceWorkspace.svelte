<script lang="ts">
	import {
		Button,
		Callout,
		NumberInput,
		SegmentedControl,
		Select,
		Spinner,
		Switch,
		toasts
	} from '@ruckc/truss-ui';
	import PlateView from '../plate/PlateView.svelte';
	import GcodeViewer from '../gcode/GcodeViewer.svelte';
	import JobOverrides from '../settings/JobOverrides.svelte';
	import JobPanel from './JobPanel.svelte';
	import type { Values } from '../settings/catalog';
	import { api, type Printer } from '../api';
	import type { ApiJob } from '../jobs';
	import { benchmarksApi, type Benchmark } from '../benchmarks';
	import type { ModelDetail } from '../catalog';

	/** A 3D model's workspace: settings on the left, the bed (placement) or a slice's G-code on the right, and the
	 * selected slice's status and actions under the settings. Slicing selects the new job; the page keeps it in the
	 * URL (/models/<id>/jobs/<job>). A benchmark model (the Calibration folder) is sliced as a calibration run: its
	 * sweep instead of custom settings, on a mesh generated for the printer. */
	let {
		model,
		file: modelFile,
		fileError,
		printers,
		job,
		gcode,
		onsliced,
		onjobchange,
		onclose,
		ondeleted
	}: {
		model: ModelDetail;
		file: File | null;
		fileError: string;
		printers: Printer[];
		job: ApiJob | null;
		gcode: string | null;
		onsliced: (jobId: number) => void;
		onjobchange: () => void;
		onclose: () => void;
		ondeleted: () => void;
	} = $props();

	let printer = $state<string | null>(null);
	let nozzle = $state<number | null>(0.4);
	let filament = $state<string | null>('PLA');
	let brickLayers = $state(true); // brick layers are the default (base profile); the switch turns them off
	let overrides = $state<Values>({});
	let derivedProfile = $state<string | null>(null);
	let busy = $state(false);
	let plate = $state<PlateView>();
	let bench = $state<Benchmark | null>(null);
	let params = $state<Record<string, number | null>>({});
	let benchFile = $state<File | null>(null);
	let mode = $state<'bed' | 'gcode'>('bed');
	const file = $derived(model.benchmark ? benchFile : modelFile);
	const bed = $derived(printers.find((p) => p.id === printer)?.bed ?? null);

	$effect(() => {
		if (printer === null && printers.length) printer = printers[0].id;
	});

	// each printer remembers its filament: choosing a printer (not opening a slice) picks what it last printed
	let filamentFor: string | null = null;
	$effect(() => {
		const p = printers.find((x) => x.id === printer);
		if (!p || filamentFor === p.id) return;
		filamentFor = p.id;
		if (p.last_filament && (!job || job.printer !== p.id)) filament = p.last_filament.toUpperCase();
	});

	// an opened slice: its settings fill the form (slicing again starts from them)
	let filledFrom = 0;
	$effect(() => {
		const j = job;
		if (!j || filledFrom === j.id) return;
		filledFrom = j.id;
		if (printers.some((p) => p.id === j.printer)) printer = j.printer;
		nozzle = Number(j.nozzle) || nozzle;
		filament = j.filament.toUpperCase();
		brickLayers = j.brick_layers;
	});

	// the G-code once the selected slice is done (and when it finishes while watching); the bed otherwise
	let shown = '';
	$effect(() => {
		const key = job ? `${job.id}:${job.status}` : '';
		if (key === shown) return;
		shown = key;
		mode = job?.status === 'done' ? 'gcode' : 'bed';
	});

	// benchmark models: the benchmark's parameters and defaults for this printer, nozzle and filament
	$effect(() => {
		const key = model.benchmark;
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
		const key = model.benchmark;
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
				.then((f) => (benchFile = f))
				.catch(() => {
					/* bad parameters: the run reports them; keep the last preview */
				});
		}, 300);
		return () => clearTimeout(timer);
	});

	const printerOptions = $derived(printers.map((p) => ({ value: p.id, label: p.name })));
	const nozzleOptions = [0.2, 0.4, 0.6, 0.8].map((n) => ({ value: n, label: `${n} mm` }));
	// the materials list (Profiles → Filament, editable): values are profile ids in upper case, as before
	let filamentInfo = $state<
		{ id: string; label: string; notes: string | null; abrasive: boolean }[]
	>([]);
	$effect(() => {
		fetch('/api/profiles')
			.then((r) => (r.ok ? r.json() : {}) as Promise<{ filament_info?: typeof filamentInfo }>)
			.then((l) => (filamentInfo = l.filament_info ?? []))
			.catch(() => {});
	});
	const filamentOptions = $derived(
		filamentInfo.length
			? filamentInfo.map((f) => ({ value: f.id.toUpperCase(), label: f.label }))
			: ['PLA', 'PETG', 'ABS', 'ASA'].map((f) => ({ value: f, label: f }))
	);
	const pickedFilament = $derived(
		filamentInfo.find((f) => f.id.toUpperCase() === filament) ?? null
	);
	const sections = $derived.by(() => {
		const { start, end, step } = params;
		if (start == null || end == null || !step) return null;
		return Math.round(Math.abs(end - start) / step) + 1;
	});

	async function slice() {
		if (!file || !printer || nozzle === null || !filament) return;
		busy = true;
		try {
			if (model.benchmark) {
				// the run generates the mesh for these parameters and this printer (what the bed shows)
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
				onsliced(j.id);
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
			if (r.source === 'mock') throw new Error('The API is not reachable: nothing was sliced');
			onsliced(Number(r.data.id));
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}
</script>

<div class="work">
	<form
		class="form"
		onsubmit={(e) => {
			e.preventDefault();
			// Enter in a Custom settings field submits this form too (the dialog sits inside it): not a slice
			if (document.activeElement?.closest('dialog')) return;
			slice();
		}}
	>
		<Select label="Printer" options={printerOptions} bind:value={printer} />
		<Select label="Nozzle" options={nozzleOptions} bind:value={nozzle} />
		<Select label="Filament" options={filamentOptions} bind:value={filament} />
		{#if pickedFilament?.abrasive}
			<Callout intent="warning">{pickedFilament.notes}</Callout>
		{/if}
		{#if model.benchmark}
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
				onslice={() => void slice()}
			/>
		{/if}
		<Button
			type="submit"
			intent="primary"
			disabled={!file || busy}
			disabledReason={file ? undefined : 'Loading the model'}
		>
			{busy ? 'Slicing…' : job ? 'Slice again' : 'Slice'}
		</Button>
		{#if job}
			<JobPanel {job} {printers} onchange={onjobchange} {onclose} {ondeleted} />
		{/if}
	</form>
	<div class="view">
		{#if job}
			<SegmentedControl
				label="Show"
				size="sm"
				options={[
					{ value: 'bed', label: 'Bed' },
					{ value: 'gcode', label: 'G-code', disabled: job.status !== 'done' }
				]}
				value={mode}
				onchange={(v) => (mode = v as 'bed' | 'gcode')}
			/>
		{/if}
		{#if fileError}
			<Callout intent="danger" title="Could not show the model">{fileError}</Callout>
		{/if}
		<!-- the bed stays mounted (hidden) under the G-code, so the placement survives switching -->
		<div class={{ hidden: mode === 'gcode' }}>
			<PlateView
				bind:this={plate}
				{file}
				{bed}
				loading={!file && !fileError}
				lockTilt={!!model.benchmark}
				fixed={bench?.movable === false}
			/>
		</div>
		{#if mode === 'gcode' && job?.status === 'done'}
			{#if gcode}
				<GcodeViewer text={gcode} />
			{:else}
				<div class="wait"><Spinner size={48} label="Loading the G-code" /></div>
			{/if}
		{/if}
	</div>
</div>

<style>
	.work {
		display: grid;
		grid-template-columns: minmax(16rem, 22rem) minmax(0, 1fr);
		gap: 1.5rem;
		align-items: start;
	}
	@media (max-width: 1000px) {
		.work {
			grid-template-columns: 1fr;
		}
	}
	.form,
	.view {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		min-width: 0;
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
	.hidden {
		display: none;
	}
	.wait {
		display: grid;
		place-items: center;
		min-height: 28rem;
	}
</style>
