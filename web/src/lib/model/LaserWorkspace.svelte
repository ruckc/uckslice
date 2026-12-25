<script lang="ts">
	import {
		Button,
		Callout,
		NumberInput,
		SegmentedControl,
		Select,
		Spinner,
		toasts
	} from '@ruckc/truss-ui';
	import type { ModelDetail } from '../catalog';
	import type { ApiJob } from '../jobs';
	import {
		fmtDuration,
		gcodeSegments,
		laserApi,
		type Anchor,
		type LaserPreset,
		type LaserPreview,
		type LaserSettings
	} from '../laser';
	import LaserPathView from '../LaserPathView.svelte';
	import JobPanel from './JobPanel.svelte';

	/** A laser design's workspace (SVG: cut or line engrave; PNG/JPEG: image engrave): settings on the left, the
	 * toolpath preview or a job's G-code on the right, the selected job under the settings. Each job is kept as a
	 * G-code version of the design and sent to uckprint on hold. */
	type LaserPrinter = {
		id: string;
		name: string;
		tools?: string[];
		laser?: { area: { x: number; y: number } };
	};
	type Toolhead = { tool: string; name: string; laser_w: number | null } | null;

	let {
		model,
		printers: allPrinters,
		job,
		gcode,
		onsliced,
		onjobchange,
		onclose,
		ondeleted
	}: {
		model: ModelDetail;
		printers: LaserPrinter[];
		job: ApiJob | null;
		gcode: string | null;
		onsliced: (jobId: number) => void;
		onjobchange: () => void;
		onclose: () => void;
		ondeleted: () => void;
	} = $props();

	const printers = $derived(allPrinters.filter((p) => (p.tools ?? ['fdm']).includes('laser')));
	let printer = $state<string | null>(null);
	let toolhead = $state<Toolhead>(null);
	let presets = $state<LaserPreset[]>([]);
	let presetStatus = $state<string | null>(null);
	let watts = $state<number | null>(10);
	let preset = $state<string | null>(null);
	let power = $state<number | null>(null);
	let speed = $state<number | null>(null);
	let passes = $state<number | null>(null);
	let interval = $state<number | null>(null);
	let levels = $state<number | null>(0);
	let anchor = $state<Anchor>('center');
	let turn = $state<number | null>(0);
	let scale = $state<number | null>(1);
	let width = $state<number | null>(null);
	let preview = $state<LaserPreview | null>(null);
	let previewError = $state('');
	let busy = $state(false);
	let mode = $state<'preview' | 'gcode'>('preview');

	const kind = $derived(model.kind === 'raster' ? 'raster' : 'vector');

	$effect(() => {
		if (printer === null && printers.length) printer = printers[0].id;
	});
	$effect(() => {
		laserApi
			.presets()
			.then((p) => ((presets = p.presets), (presetStatus = p.status)))
			.catch(() => {});
	});
	// the mounted module, as uckprint detects it (null while the printer is off)
	$effect(() => {
		const pid = printer;
		toolhead = null;
		if (!pid) return;
		fetch(`/api/printers/${pid}/status`)
			.then((r) => (r.ok ? r.json() : null))
			.then((s) => {
				toolhead = s?.toolhead ?? null;
				if (toolhead?.laser_w) watts = toolhead.laser_w;
			})
			.catch(() => {});
	});
	// the job's G-code once it is ready; the live preview otherwise
	let shown = '';
	$effect(() => {
		const key = job ? `${job.id}:${job.status}` : '';
		if (key === shown) return;
		shown = key;
		mode = job?.status === 'done' ? 'gcode' : 'preview';
	});

	const presetOptions = $derived([
		{ value: '', label: 'Custom (no preset)' },
		...presets
			.filter((p) => p.mode === kind && (watts === null || p.laser_w === watts))
			.map((p) => ({ value: p.id, label: p.name }))
	]);
	function applyPreset(id: string | null) {
		preset = id || null;
		const p = presets.find((x) => x.id === id);
		if (!p) return;
		power = p.power_pct;
		speed = p.speed;
		passes = p.passes;
		interval = p.line_interval ?? interval;
		levels = p.levels ?? 0;
	}

	// start from the first preset that fits the module and the design
	$effect(() => {
		if (preset === null && power === null && presetOptions.length > 1)
			applyPreset(String(presetOptions[1].value));
	});

	const settings = $derived<LaserSettings | null>(
		printer
			? {
					model_id: model.id,
					printer,
					preset,
					power_pct: power,
					speed,
					passes,
					anchor,
					...(kind === 'vector'
						? { rot_z: turn ?? 0, scale: scale ?? 1 }
						: { line_interval: interval, levels, width_mm: width })
				}
			: null
	);
	$effect(() => {
		const s = settings;
		if (!s) return;
		const body = $state.snapshot(s) as LaserSettings;
		const t = setTimeout(() => {
			laserApi
				.preview(body)
				.then((p) => {
					preview = p;
					previewError = '';
					if (kind === 'raster' && width === null) width = p.size_mm[0];
				})
				.catch((e) => (previewError = e instanceof Error ? e.message : String(e)));
		}, 300);
		return () => clearTimeout(t);
	});

	async function create() {
		if (!settings) return;
		busy = true;
		try {
			const j = await laserApi.create($state.snapshot(settings) as LaserSettings);
			onsliced(j.id);
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}

	const anchorOptions: { value: Anchor; label: string }[] = [
		{ value: 'center', label: 'Design centered on the origin' },
		{ value: 'bottom-left', label: 'Bottom-left corner on the origin' }
	];
	const levelOptions = [
		{ value: 0, label: 'Greyscale (power follows darkness)' },
		{ value: 2, label: 'Black and white (threshold)' },
		{ value: 4, label: '4 shades' },
		{ value: 8, label: '8 shades' }
	];
	const wattOptions = [
		{ value: 10, label: '10 W module' },
		{ value: 1.6, label: '1.6 W module' }
	];
</script>

<div class="work">
	<form
		class="form"
		onsubmit={(e) => {
			e.preventDefault();
			create();
		}}
	>
		<p class="note">{kind === 'vector' ? 'Vector: cut or line engrave' : 'Image: engrave'}</p>
		{#if printers.length === 0}
			<Callout intent="warning" title="No laser printer">
				No printer is configured with a laser toolhead.
			</Callout>
		{/if}
		<Select
			label="Printer"
			options={printers.map((p) => ({ value: p.id, label: p.name }))}
			value={printer}
			onchange={(v: string | null) => (printer = v)}
		/>
		<p class="note" data-testid="toolhead">
			{#if toolhead}
				Mounted: {toolhead.name}{toolhead.tool !== 'laser'
					? ' (not the laser: swap the module first)'
					: ''}
			{:else}
				Mounted toolhead unknown (the printer is off or not connected)
			{/if}
		</p>
		<Select
			label="Laser module"
			options={wattOptions}
			value={watts}
			onchange={(v: number | null) => (watts = v)}
		/>
		<Select
			label="Material preset"
			options={presetOptions}
			value={preset ?? ''}
			onchange={(v: string | null) => applyPreset(v)}
		/>
		{#if presetStatus === 'unverified'}
			<p class="note">
				Presets are starting points, not yet tested on this machine: try scrap first.
			</p>
		{/if}
		<div class="pair">
			<NumberInput label="Power (%)" min={0} max={100} step={5} bind:value={power} />
			<NumberInput label="Speed (mm/min)" min={1} max={20000} step={50} bind:value={speed} />
		</div>
		<NumberInput label="Passes" min={1} max={50} step={1} bind:value={passes} />
		{#if kind === 'raster'}
			<div class="pair">
				<NumberInput label="Width (mm)" min={1} max={1000} step={1} bind:value={width} />
				<NumberInput
					label="Line interval (mm)"
					min={0.02}
					max={2}
					step={0.01}
					bind:value={interval}
				/>
			</div>
			<Select
				label="Shading"
				options={levelOptions}
				value={levels ?? 0}
				onchange={(v: number | null) => (levels = v)}
			/>
		{:else}
			<div class="pair">
				<NumberInput label="Scale" min={0.01} max={100} step={0.1} bind:value={scale} />
				<NumberInput label="Turn (deg)" step={15} bind:value={turn} />
			</div>
		{/if}
		<Select
			label="Placement"
			options={anchorOptions}
			value={anchor}
			onchange={(v: Anchor | null) => (anchor = v ?? 'center')}
		/>
		<Callout intent="primary" title="At the machine">
			Coordinates start at the work origin: jog the laser to where the design goes and set the
			origin there, and set the focus, before releasing the job. uckprint holds it until then, turns
			the laser off on pause and cancel, and refuses to start with the enclosure door open. Watch
			the first jobs.
		</Callout>
		<Button type="submit" intent="primary" disabled={!settings || busy || !!previewError}>
			{busy ? 'Making the job…' : 'Create laser job'}
		</Button>
		{#if job}
			<JobPanel {job} printers={allPrinters} onchange={onjobchange} {onclose} {ondeleted} />
		{/if}
	</form>
	<div class="view">
		{#if job}
			<SegmentedControl
				label="Show"
				size="sm"
				options={[
					{ value: 'preview', label: 'Preview' },
					{ value: 'gcode', label: 'Job G-code', disabled: job.status !== 'done' }
				]}
				value={mode}
				onchange={(v) => (mode = v as 'preview' | 'gcode')}
			/>
		{/if}
		{#if mode === 'gcode' && job?.status === 'done'}
			{#if gcode}
				<LaserPathView segments={gcodeSegments(gcode)} />
			{:else}
				<div class="wait"><Spinner size={48} label="Loading the G-code" /></div>
			{/if}
		{:else}
			{#if previewError}
				<Callout intent="danger" title="Can't make this">{previewError}</Callout>
			{/if}
			<LaserPathView segments={preview?.segments ?? []} area={preview?.area ?? null} />
			{#if preview}
				<p class="note" data-testid="laser-summary">
					Size {preview.size_mm[0].toFixed(1)} × {preview.size_mm[1].toFixed(1)} mm · burn {(
						preview.burn_mm / 1000
					).toFixed(2)} m · about {fmtDuration(preview.estimated_s)}{preview.truncated
						? ' · preview shows part of the toolpath'
						: ''}
				</p>
			{/if}
		{/if}
	</div>
</div>

<style>
	.work {
		display: grid;
		grid-template-columns: minmax(18rem, 22rem) minmax(0, 1fr);
		gap: 1.5rem;
		align-items: start;
	}
	@media (max-width: 900px) {
		.work {
			grid-template-columns: 1fr;
		}
	}
	.form,
	.view,
	.pair {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		min-width: 0;
	}
	.note {
		margin: 0;
		opacity: 0.75;
		font-size: 0.85rem;
	}
	.wait {
		display: grid;
		place-items: center;
		min-height: 20rem;
	}
</style>
