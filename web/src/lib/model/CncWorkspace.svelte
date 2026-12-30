<script lang="ts">
	import {
		Button,
		Callout,
		Input,
		NumberInput,
		SegmentedControl,
		Select,
		Switch,
		toasts
	} from '@ruckc/truss-ui';
	import type { ModelDetail } from '../catalog';
	import type { ApiJob } from '../jobs';
	import { fmtDuration } from '../laser';
	import {
		cncApi,
		type Bit,
		type CncOrigin,
		type CncPreview,
		type CncRecord,
		type CncSettings
	} from '../cnc';
	import CncPathView from '../CncPathView.svelte';
	import JobPanel from './JobPanel.svelte';

	/** A CNC file's workspace (.cnc/.nc: a finished toolpath, made elsewhere): what it needs at the machine on the left
	 * (bit, spindle, stock, origin, part order), the checked toolpath in 3D on the right. Each job is kept as a
	 * version of the file and sent to uckprint on hold; it starts only after the bit is declared at the machine. */
	type CncPrinter = {
		id: string;
		name: string;
		tools?: string[];
		cnc?: { area: { x: number; y: number } } | null;
	};
	type Toolhead = { tool: string; name: string } | null;

	let {
		model,
		printers: allPrinters,
		job,
		onsliced,
		onjobchange,
		onclose,
		ondeleted
	}: {
		model: ModelDetail;
		printers: CncPrinter[];
		job: ApiJob | null;
		onsliced: (jobId: number) => void;
		onjobchange: () => void;
		onclose: () => void;
		ondeleted: () => void;
	} = $props();

	const printers = $derived(allPrinters.filter((p) => (p.tools ?? ['fdm']).includes('cnc')));
	let printer = $state<string | null>(null);
	let toolhead = $state<Toolhead>(null);
	let bitType = $state<Bit['type']>('flat');
	let diameter = $state<number | null>(3.175);
	let flutes = $state<number | null>(2);
	let angle = $state<number | null>(30);
	let rpm = $state<number | null>(12000);
	let sx = $state<number | null>(100);
	let sy = $state<number | null>(100);
	let sz = $state<number | null>(10);
	let origin = $state<CncOrigin>('stock-top-center');
	let material = $state('MDF');
	let inSequence = $state(false);
	let group = $state('');
	let part = $state<number | null>(1);
	let parts = $state<number | null>(2);
	let label = $state('');
	let preview = $state<CncPreview | null>(null);
	let previewError = $state('');
	let busy = $state(false);

	$effect(() => {
		if (printer === null && printers.length) printer = printers[0].id;
	});
	$effect(() => {
		const pid = printer;
		toolhead = null;
		if (!pid) return;
		fetch(`/api/printers/${pid}/status`)
			.then((r) => (r.ok ? r.json() : null))
			.then((s) => (toolhead = s?.toolhead ?? null))
			.catch(() => {});
	});
	// an opened job: its settings fill the form
	let filledFrom = 0;
	$effect(() => {
		const j = job as (ApiJob & { cnc?: CncRecord }) | null;
		if (!j?.cnc || filledFrom === j.id) return;
		filledFrom = j.id;
		const c = j.cnc;
		bitType = c.bit.type;
		diameter = c.bit.diameter_mm;
		flutes = c.bit.flutes ?? null;
		angle = c.bit.angle_deg ?? angle;
		rpm = c.spindle_rpm;
		[sx, sy, sz] = [c.stock_mm.x, c.stock_mm.y, c.stock_mm.z];
		origin = c.origin;
		material = c.material;
		inSequence = !!c.sequence;
		if (c.sequence) {
			group = c.sequence.group;
			part = c.sequence.index + 1;
			parts = c.sequence.count;
			label = c.sequence.label ?? '';
		}
	});
	$effect(() => {
		if (!group) group = model.name;
	});

	const stock = $derived(sx && sy && sz ? { x: sx, y: sy, z: sz } : null);
	$effect(() => {
		const pid = printer;
		const body = { model_id: model.id, printer: pid ?? '', stock_mm: stock, origin };
		if (!pid) return;
		const t = setTimeout(() => {
			cncApi
				.preview($state.snapshot(body))
				.then((p) => ((preview = p), (previewError = '')))
				.catch((e) => (previewError = e instanceof Error ? e.message : String(e)));
		}, 300);
		return () => clearTimeout(t);
	});

	const settings = $derived<CncSettings | null>(
		printer && stock && diameter && rpm && material.trim()
			? {
					model_id: model.id,
					printer,
					bit: {
						type: bitType,
						diameter_mm: diameter,
						flutes: flutes || null,
						angle_deg: bitType === 'v' ? angle : null
					},
					spindle_rpm: rpm,
					stock_mm: stock,
					origin,
					material: material.trim(),
					sequence:
						inSequence && group.trim() && part && parts
							? {
									group: group.trim(),
									index: part - 1,
									count: parts,
									label: label.trim() || null
								}
							: null
				}
			: null
	);

	async function create() {
		if (!settings) return;
		busy = true;
		try {
			const j = await cncApi.create($state.snapshot(settings) as CncSettings);
			onsliced(j.id);
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}

	const bitOptions = [
		{ value: 'flat', label: 'Flat end mill' },
		{ value: 'ball', label: 'Ball nose' },
		{ value: 'v', label: 'V bit' }
	];
	const originOptions: { value: CncOrigin; label: string }[] = [
		{ value: 'stock-top-center', label: 'Centre of the stock top' },
		{ value: 'stock-top-front-left', label: 'Front-left corner of the stock top' }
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
		<p class="note">CNC toolpath: checked, not generated</p>
		{#if printers.length === 0}
			<Callout intent="warning" title="No CNC printer">
				No printer is configured with a CNC toolhead.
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
				Mounted: {toolhead.name}{toolhead.tool !== 'cnc'
					? ' (not the CNC module: swap it first)'
					: ''}
			{:else}
				Mounted toolhead unknown (the printer is off or not connected)
			{/if}
		</p>
		<SegmentedControl
			label="Bit"
			size="sm"
			options={bitOptions}
			value={bitType}
			onchange={(v) => (bitType = v as Bit['type'])}
		/>
		<div class="pair">
			<NumberInput label="Diameter (mm)" min={0.1} max={25} step={0.1} bind:value={diameter} />
			{#if bitType === 'v'}
				<NumberInput label="Angle (°)" min={1} max={179} step={5} bind:value={angle} />
			{:else}
				<NumberInput label="Flutes" min={1} max={8} step={1} bind:value={flutes} />
			{/if}
		</div>
		<div class="pair">
			<NumberInput label="Spindle (rpm)" min={1} max={30000} step={500} bind:value={rpm} />
			<Input label="Material" bind:value={material} />
		</div>
		<div class="triple">
			<NumberInput label="Stock X (mm)" min={1} max={1000} step={1} bind:value={sx} />
			<NumberInput label="Stock Y (mm)" min={1} max={1000} step={1} bind:value={sy} />
			<NumberInput label="Stock Z (mm)" min={0.5} max={300} step={0.5} bind:value={sz} />
		</div>
		<Select
			label="Work origin (Z0 = stock top)"
			options={originOptions}
			value={origin}
			onchange={(v: CncOrigin | null) => (origin = v ?? 'stock-top-center')}
		/>
		<Switch
			label="One of several files for this part"
			description="Roughing, finishing, underside: uckprint runs them in order"
			checked={inSequence}
			onchange={(c: boolean) => (inSequence = c)}
		/>
		{#if inSequence}
			<Input label="Part (shared by its files)" bind:value={group} />
			<div class="triple">
				<NumberInput label="File" min={1} max={20} step={1} bind:value={part} />
				<NumberInput label="Of" min={1} max={20} step={1} bind:value={parts} />
				<Input label="Label" placeholder="roughing" bind:value={label} />
			</div>
		{/if}
		<Callout intent="primary" title="At the machine">
			Fit the bit, set X/Y on the origin and touch off Z on the stock top, then declare the bit in
			the printer's readiness. uckprint holds the job until then, lifts and stops the spindle on
			pause and cancel, and refuses to start with the enclosure door open. Don't home between the
			files of one part: homing loses the origin.
		</Callout>
		<Button
			type="submit"
			intent="primary"
			disabled={!settings || busy || !!previewError || !preview?.ok}
		>
			{busy ? 'Checking…' : 'Create CNC job'}
		</Button>
		{#if job}
			<JobPanel {job} printers={allPrinters} onchange={onjobchange} {onclose} {ondeleted} />
		{/if}
	</form>
	<div class="view">
		{#if previewError}
			<Callout intent="danger" title="Can't check this file">{previewError}</Callout>
		{/if}
		{#if preview?.errors.length}
			<Callout intent="danger" title="Not safe to run" data-testid="cnc-errors">
				<ul>
					{#each preview.errors as e, i (i)}<li>{e}</li>{/each}
				</ul>
			</Callout>
		{/if}
		{#if preview?.warnings.length}
			<Callout intent="warning" title="Check these">
				<ul>
					{#each preview.warnings as w, i (i)}<li>{w}</li>{/each}
				</ul>
			</Callout>
		{/if}
		<CncPathView segments={preview?.segments ?? []} {stock} {origin} />
		{#if preview?.size_mm}
			<p class="note" data-testid="cnc-summary">
				Toolpath {preview.size_mm.x.toFixed(1)} × {preview.size_mm.y.toFixed(1)} mm, deepest Z {preview.bounds_mm?.z[0].toFixed(
					2
				)} · cutting {(preview.cut_mm / 1000).toFixed(2)} m · about {fmtDuration(
					preview.estimated_s
				)}{preview.segments_total > preview.segments.length
					? ' · preview shows part of the toolpath'
					: ''}
			</p>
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
	.view {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		min-width: 0;
	}
	.pair,
	.triple {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: 0.5rem;
	}
	.triple {
		grid-template-columns: repeat(3, minmax(0, 1fr));
	}
	.pair > :global(*),
	.triple > :global(*) {
		min-width: 0;
	}
	.note {
		margin: 0;
		opacity: 0.75;
		font-size: 0.85rem;
	}
	ul {
		margin: 0;
		padding-left: 1.1rem;
	}
</style>
