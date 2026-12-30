<script lang="ts">
	import { Badge, Button, Callout, Select, Spinner, Switch, toasts } from '@ruckc/truss-ui';
	import type { ModelDetail } from '../catalog';
	import type { ApiJob } from '../jobs';
	import {
		overprintApi,
		type OverprintBody,
		type OverprintCheck,
		type OverprintPart
	} from '../overprint';
	import JobPanel from './JobPanel.svelte';

	/** Overprinting a multi-part 3MF (terrainprint's overprint export: land, water, roads, buildings): a filament per
	 * part in print order, base first; the toolhead check against what the earlier colours leave on the bed, as a
	 * top-down pass/fail map; then one job that prints colour after colour, pausing for each filament swap. */
	type FdmPrinter = { id: string; name: string; nozzles?: (number | string)[]; tools?: string[] };
	let {
		model,
		parts,
		printers: allPrinters,
		job,
		onsliced,
		onjobchange,
		onclose,
		ondeleted
	}: {
		model: ModelDetail;
		parts: OverprintPart[];
		printers: FdmPrinter[];
		job: ApiJob | null;
		onsliced: (jobId: number) => void;
		onjobchange: () => void;
		onclose: () => void;
		ondeleted: () => void;
	} = $props();

	// the printers overprint.py has toolhead dimensions for
	const KNOWN = ['ender5', 'a350'];
	const printers = $derived(
		allPrinters.filter((p) => (p.tools ?? ['fdm']).includes('fdm') && KNOWN.includes(p.id))
	);
	let printer = $state<string | null>(null);
	let nozzle = $state<string | null>('0.4');
	let duct = $state(true);
	let allowPartial = $state(false);
	type Row = { part: string; colour: string | null; filament: string | null; on: boolean };
	let rows = $state<Row[]>([]);
	let check = $state<OverprintCheck | null>(null);
	let checkError = $state('');
	let checking = $state(false);
	let busy = $state(false);

	$effect(() => {
		if (printer === null && printers.length) printer = printers[0].id;
	});
	// the file's order (extruder numbers) is the default print order
	let rowsFor = '';
	$effect(() => {
		const key = `${model.id}:${parts.map((p) => p.name).join(',')}`;
		if (rowsFor === key) return;
		rowsFor = key;
		rows = parts.map((p) => ({ part: p.name, colour: p.colour, filament: 'pla', on: true }));
	});
	// an opened job: its plan fills the form
	let filledFrom = 0;
	$effect(() => {
		const plan = (
			job as (ApiJob & { overprint?: { colours?: { part: string; filament: string }[] } }) | null
		)?.overprint;
		if (!job || !plan?.colours?.length || filledFrom === job.id) return;
		filledFrom = job.id;
		const used = plan.colours.map((c) => c.part);
		rows = [
			...plan.colours.map((c) => ({
				part: c.part,
				colour: parts.find((p) => p.name === c.part)?.colour ?? null,
				filament: c.filament,
				on: true
			})),
			...parts
				.filter((p) => !used.includes(p.name))
				.map((p) => ({ part: p.name, colour: p.colour, filament: 'pla', on: false }))
		];
		printer = job.printer;
		nozzle = job.nozzle;
	});

	let filamentInfo = $state<{ id: string; label: string }[]>([]);
	$effect(() => {
		fetch('/api/profiles')
			.then((r) => (r.ok ? r.json() : {}) as Promise<{ filament_info?: typeof filamentInfo }>)
			.then((l) => (filamentInfo = l.filament_info ?? []))
			.catch(() => {});
	});
	const filamentOptions = $derived(
		(filamentInfo.length
			? filamentInfo
			: ['pla', 'petg', 'abs', 'asa'].map((id) => ({ id, label: id.toUpperCase() }))
		).map((f) => ({ value: f.id, label: f.label }))
	);
	const nozzleOptions = $derived(
		(printers.find((p) => p.id === printer)?.nozzles ?? ['0.4']).map((n) => ({
			value: String(n),
			label: `${n} mm`
		}))
	);

	const body = $derived<OverprintBody | null>(
		printer && nozzle && rows.filter((r) => r.on).length >= 2 && rows.every((r) => r.filament)
			? {
					model_id: model.id,
					printer,
					nozzle,
					colours: rows
						.filter((r) => r.on)
						.map((r) => ({ part: r.part, filament: r.filament as string })),
					toolhead: { duct },
					allow_partial: allowPartial
				}
			: null
	);
	// check whenever the plan changes (it takes a few seconds: the toolhead against every piece)
	let seq = 0;
	$effect(() => {
		const b = body ? ($state.snapshot(body) as OverprintBody) : null;
		check = null;
		checkError = '';
		if (!b) return;
		const n = ++seq;
		const t = setTimeout(() => {
			checking = true;
			overprintApi
				.check(b)
				.then((c) => {
					if (n === seq) check = c;
				})
				.catch((e) => {
					if (n === seq) checkError = e instanceof Error ? e.message : String(e);
				})
				.finally(() => {
					if (n === seq) checking = false;
				});
		}, 500);
		return () => clearTimeout(t);
	});

	function move(i: number, d: -1 | 1) {
		const j = i + d;
		if (j < 0 || j >= rows.length) return;
		const r = [...rows];
		[r[i], r[j]] = [r[j], r[i]];
		rows = r;
	}

	async function create() {
		if (!body) return;
		busy = true;
		try {
			const j = await overprintApi.create($state.snapshot(body) as OverprintBody);
			onsliced(j.id);
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}
	const fmtMm = (v: number | null) => (v == null ? '–' : `${v.toFixed(2)} mm`);
</script>

<div class="work">
	<form
		class="form"
		onsubmit={(e) => {
			e.preventDefault();
			create();
		}}
	>
		<p class="note">Overprint: one colour after another onto the part on the bed</p>
		{#if printers.length === 0}
			<Callout intent="warning" title="No printer to overprint with">
				Overprinting needs the toolhead's dimensions; only the Ender 5 and the A350 have them.
			</Callout>
		{/if}
		<div class="pair">
			<Select
				label="Printer"
				options={printers.map((p) => ({ value: p.id, label: p.name }))}
				value={printer}
				onchange={(v: string | null) => (printer = v)}
			/>
			<Select
				label="Nozzle"
				options={nozzleOptions}
				value={nozzle}
				onchange={(v: string | null) => (nozzle = v)}
			/>
		</div>
		{#if printer === 'ender5'}
			<Switch
				label="Part-cooling duct on"
				description="Off, the toolhead reaches closer to hills (the heater block is then the limit)"
				checked={duct}
				onchange={(c: boolean) => (duct = c)}
			/>
		{/if}
		<fieldset class="order">
			<legend>Print order (the first is the base)</legend>
			{#each rows as r, i (r.part)}
				<div class="row" data-testid={`overprint-part-${r.part}`}>
					<span class="swatch" style:background={r.colour ?? 'transparent'} aria-hidden="true"
					></span>
					<Switch
						label={r.part}
						checked={r.on}
						disabled={i === 0}
						onchange={(c: boolean) => (rows[i].on = c)}
					/>
					<Select
						label={`Filament for ${r.part}`}
						options={filamentOptions}
						value={r.filament}
						onchange={(v: string | null) => (rows[i].filament = v)}
					/>
					<Button
						icon="chevron-up"
						size="sm"
						variant="minimal"
						aria-label={`Print ${r.part} earlier`}
						title="Earlier"
						disabled={i === 0}
						onclick={() => move(i, -1)}
					/>
					<Button
						icon="chevron-down"
						size="sm"
						variant="minimal"
						aria-label={`Print ${r.part} later`}
						title="Later"
						disabled={i === rows.length - 1}
						onclick={() => move(i, 1)}
					/>
				</div>
			{/each}
		</fieldset>
		<Switch
			label="Leave out pieces that collide"
			description="Print those separately and glue them in place"
			checked={allowPartial}
			onchange={(c: boolean) => (allowPartial = c)}
		/>
		<Callout intent="primary" title="At the printer">
			After each colour the printer parks above the part and pauses. Load the next filament, purge
			it with Extrude, then Resume. Don't home or move the part while it waits.
		</Callout>
		<Button
			type="submit"
			intent="primary"
			icon="print"
			disabled={!body || busy || checking || !check?.printable}
		>
			{busy ? 'Creating…' : 'Create overprint job'}
		</Button>
		{#if job}
			<JobPanel {job} printers={allPrinters} onchange={onjobchange} {onclose} {ondeleted} />
		{/if}
	</form>
	<div class="view">
		{#if checking}
			<p class="note">
				<Spinner size={16} label="Checking" /> Checking the toolhead against the part…
			</p>
		{/if}
		{#if checkError}
			<Callout intent="danger" title="Can't check this plan">{checkError}</Callout>
		{/if}
		{#if check}
			{#if !check.printable}
				<Callout
					intent="danger"
					title="The toolhead would hit the part"
					data-testid="overprint-fail"
				>
					Change the order, take the duct off, or leave out the colliding pieces (print them
					separately and glue them in place).
				</Callout>
			{:else if !check.ok}
				<Callout intent="warning" title="Some pieces are left out">
					{check.dropped.length} piece{check.dropped.length === 1 ? '' : 's'} collide and won't be printed:
					print them separately and glue them in place.
				</Callout>
			{/if}
			{#if check.map}
				<figure class="map">
					<img
						src={check.map.png}
						alt="Top-down map of where the toolhead clears the part and where it would hit"
					/>
					<figcaption class="legend">
						{#each check.map.legend as l (l.key)}
							<span><i style:background={l.colour}></i>{l.label}</span>
						{/each}
					</figcaption>
				</figure>
			{/if}
			<ol class="phases" data-testid="overprint-phases">
				{#each check.phases as ph (ph.phase)}
					<li>
						<strong>{ph.part}</strong> · {ph.filament.toUpperCase()}
						{#if ph.phase === 1}
							<Badge>base</Badge>
						{:else}
							<Badge intent={ph.ok ? 'success' : 'danger'}>
								{ph.ok
									? 'clears'
									: `${ph.failing_pieces} of ${ph.pieces} piece${ph.pieces === 1 ? '' : 's'} hit`}
							</Badge>
							<span class="note">
								least clearance {fmtMm(ph.min_clearance_mm)}{ph.grazing_pieces
									? ` · ${ph.grazing_pieces} graze an edge`
									: ''}
							</span>
							{#if ph.regions.length}
								<ul>
									{#each ph.regions.slice(0, 5) as r, k (k)}
										<li>
											{r.solid.replaceAll('_', ' ')} by {(-r.worst_mm).toFixed(2)} mm at X {r.x_min.toFixed(
												0
											)}–{r.x_max.toFixed(0)}, Y {r.y_min.toFixed(0)}–{r.y_max.toFixed(0)}
										</li>
									{/each}
									{#if ph.regions_total > 5}<li>and {ph.regions_total - 5} more</li>{/if}
								</ul>
							{/if}
						{/if}
					</li>
				{/each}
			</ol>
			{#if check.skipped_parts.length}
				<p class="note">Not printed: {check.skipped_parts.join(', ')}</p>
			{/if}
		{/if}
	</div>
</div>

<style>
	.work {
		display: grid;
		grid-template-columns: minmax(18rem, 24rem) minmax(0, 1fr);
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
	.pair {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: 0.5rem;
	}
	.order {
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
		border: 1px solid var(--tr-outline-variant, #d0d5dd);
		border-radius: 0.5rem;
		padding: 0.5rem 0.75rem;
		margin: 0;
	}
	.order legend {
		font-size: 0.85rem;
		padding: 0 0.25rem;
	}
	.row {
		display: grid;
		grid-template-columns: 0.9rem minmax(6rem, 1fr) minmax(6rem, 1fr) auto auto;
		gap: 0.4rem;
		align-items: center;
	}
	.swatch {
		width: 0.9rem;
		height: 0.9rem;
		border-radius: 50%;
		border: 1px solid var(--tr-outline-variant, #ccc);
	}
	.note {
		margin: 0;
		opacity: 0.75;
		font-size: 0.85rem;
		display: inline-flex;
		gap: 0.4rem;
		align-items: center;
	}
	.map {
		margin: 0;
	}
	.map img {
		max-width: 100%;
		image-rendering: pixelated;
		border: 1px solid var(--tr-outline-variant, #ddd);
	}
	.legend {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem 1rem;
		font-size: 0.8rem;
	}
	.legend i {
		display: inline-block;
		width: 0.75rem;
		height: 0.75rem;
		margin-right: 0.3rem;
		vertical-align: -0.1rem;
	}
	.phases {
		margin: 0;
		padding-left: 1.2rem;
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
	}
	.phases ul {
		margin: 0.2rem 0 0;
		padding-left: 1.1rem;
		font-size: 0.85rem;
	}
</style>
