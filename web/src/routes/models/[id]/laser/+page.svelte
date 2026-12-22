<script lang="ts">
	import {
		Breadcrumbs,
		Button,
		Callout,
		EmptyState,
		NumberInput,
		Page,
		Select,
		toasts
	} from '@ruckc/truss-ui';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { catalogApi, fmtBytes, type ModelDetail } from '../../../../lib/catalog';
	import {
		fmtDuration,
		laserApi,
		type Anchor,
		type LaserPreset,
		type LaserPreview,
		type LaserSettings
	} from '../../../../lib/laser';
	import LaserPathView from '../../../../lib/LaserPathView.svelte';

	/** A laser design (SVG: cut or line engrave; PNG/JPEG: image engrave) made into laser G-code for a printer with a
	 * laser toolhead. The job is kept as a G-code version of the design and sent to uckprint on hold. */
	type LaserPrinter = {
		id: string;
		name: string;
		tools: string[];
		laser?: { area: { x: number; y: number } };
	};
	type Toolhead = { tool: string; name: string; laser_w: number | null } | null;

	const modelId = $derived(Number(page.params.id));
	let model = $state<ModelDetail | null>(null);
	let loadError = $state('');
	let printers = $state<LaserPrinter[]>([]);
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

	const kind = $derived(model?.kind === 'raster' ? 'raster' : 'vector');

	$effect(() => {
		const id = modelId;
		model = null;
		loadError = '';
		catalogApi
			.model(id)
			.then((m) => (model = m))
			.catch((e) => (loadError = e instanceof Error ? e.message : String(e)));
	});
	$effect(() => {
		fetch('/api/printers')
			.then((r) => (r.ok ? r.json() : []))
			.then((all: LaserPrinter[]) => {
				printers = all.filter((p) => (p.tools ?? ['fdm']).includes('laser'));
				printer ??= printers[0]?.id ?? null;
			})
			.catch(() => {});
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
		model && printer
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
			toasts.success(`Laser job ${j.id} ready: send it to the printer from its page`);
			await goto(`/jobs/${j.id}`);
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}

	const crumbs = $derived([
		{ label: 'Models', href: '/models' },
		...(model?.folder_path ?? []).map((f) => ({ label: f.name, href: `/models/folders/${f.id}` })),
		{ label: model?.name ?? 'Design', href: `/models/${modelId}` },
		{ label: 'Laser', href: `/models/${modelId}/laser` }
	]);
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

<Page
	title={model ? `Laser ${model.name}` : 'Laser'}
	subtitle="Each laser job becomes a G-code version of the design"
>
	{#if loadError}
		<EmptyState title="Design not found" description={loadError}>
			{#snippet actions()}
				<Button href="/models">Back to the catalog</Button>
			{/snippet}
		</EmptyState>
	{:else if model && model.kind === 'mesh'}
		<EmptyState title="This is a 3D model" description="Laser jobs take SVG, PNG or JPEG designs.">
			{#snippet actions()}
				<Button href={`/models/${model?.id}/slice`}>Slice it instead</Button>
			{/snippet}
		</EmptyState>
	{:else}
		<Breadcrumbs items={crumbs} />
		<div class="layout">
			<form
				class="form"
				onsubmit={(e) => {
					e.preventDefault();
					create();
				}}
			>
				{#if model}
					<p class="note">
						<a href={`/models/${model.id}`}>{model.name}</a> · {model.filename} · {fmtBytes(
							model.size_bytes
						)} · {kind === 'vector' ? 'vector: cut or line engrave' : 'image: engrave'}
					</p>
				{/if}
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
					origin there, and set the focus, before releasing the job. uckprint holds it until then,
					turns the laser off on pause and cancel, and refuses to start with the enclosure door
					open. Watch the first jobs.
				</Callout>
				<Button type="submit" intent="primary" disabled={!settings || busy || !!previewError}>
					Create laser job
				</Button>
			</form>
			<div class="side">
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
			</div>
		</div>
	{/if}
</Page>

<style>
	.layout {
		display: grid;
		grid-template-columns: minmax(18rem, 22rem) minmax(0, 1fr);
		gap: 1.5rem;
		margin-top: 1rem;
		align-items: start;
	}
	@media (max-width: 900px) {
		.layout {
			grid-template-columns: 1fr;
		}
	}
	.form,
	.side {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	.pair {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	.note {
		margin: 0;
		opacity: 0.75;
		font-size: 0.85rem;
	}
</style>
