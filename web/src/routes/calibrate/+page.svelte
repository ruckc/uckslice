<script lang="ts">
	import { Badge, Button, Callout, Card, Page, Panel, Select } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import { api, type Printer } from '../../lib/api';
	import {
		benchmarksApi,
		BENCH_NAMES,
		type Benchmark,
		type CalibrationResult
	} from '../../lib/benchmarks';
	import { fmtTime } from '../../lib/catalog';

	let printers = $state<Printer[]>([]);
	let printer = $state<string | null>(null);
	let nozzle = $state<string | null>('0.4');
	let filament = $state<string | null>('pla');
	let list = $state<Benchmark[]>([]);
	let results = $state<CalibrationResult[]>([]);
	let error = $state('');

	const current = $derived(printers.find((p) => p.id === printer));
	const nozzleOptions = $derived(
		(current?.nozzles ?? [0.4]).map((n) => ({ value: String(n), label: `${n} mm` }))
	);
	const filamentOptions = $derived(
		(current?.filaments ?? ['PLA']).map((f) => ({ value: f.toLowerCase(), label: f.toUpperCase() }))
	);
	const mine = $derived(
		results.filter((r) => r.printer === printer && r.nozzle === nozzle && r.filament === filament)
	);

	onMount(async () => {
		try {
			printers = (await api.printers()).data;
			printer = printers[0]?.id ?? null;
			results = await benchmarksApi.results();
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	});

	$effect(() => {
		if (!printer || !nozzle || !filament) return;
		const [p, n, f] = [printer, nozzle, filament];
		benchmarksApi
			.list(p, n, f)
			.then((l) => {
				list = l;
				error = '';
			})
			.catch((e) => (error = e instanceof Error ? e.message : String(e)));
	});

	function resultText(r: CalibrationResult): string {
		const x = r.result;
		if (!x) return 'printed, not judged yet';
		if (x.pick_label) return `best: ${x.pick_label}`;
		return x.verdict === 'success' ? 'passed' : 'failed';
	}
</script>

<Page
	title="Calibrate"
	subtitle="Benchmark prints to tune each printer, nozzle and filament, with what each run found"
>
	<Callout intent="primary" title="How it works">
		Each benchmark is a model in the catalog's Calibration folder. Open it in the slicer, set the
		sweep and slice; send and print it like any job, then on its model page mark the best section
		(the temperature, flow or K that looked best). The result shows up here for that printer, nozzle
		and filament.
	</Callout>
	{#if error}<p class="err" role="alert">{error}</p>{/if}

	<div class="combo">
		<Select
			label="Printer"
			options={printers.map((p) => ({ value: p.id, label: p.name }))}
			bind:value={printer}
		/>
		<Select label="Nozzle" options={nozzleOptions} bind:value={nozzle} />
		<Select label="Filament" options={filamentOptions} bind:value={filament} />
	</div>

	<Panel
		title="What we know"
		subtitle={`${current?.name ?? ''}, ${nozzle} mm, ${(filament ?? '').toUpperCase()}`}
	>
		{#if mine.length === 0}
			<p class="muted">No benchmark prints for this combination yet.</p>
		{:else}
			<table class="results">
				<thead>
					<tr><th>Benchmark</th><th>Result</th><th>Prints</th><th>Last printed</th><th></th></tr>
				</thead>
				<tbody>
					{#each mine as r (r.benchmark)}
						<tr>
							<td>{BENCH_NAMES[r.benchmark] ?? r.benchmark}</td>
							<td>
								<Badge
									intent={!r.result
										? 'neutral'
										: r.result.verdict === 'failure' && !r.result.pick_label
											? 'danger'
											: 'success'}
								>
									{resultText(r)}
								</Badge>
								{#if r.result?.notes}<small class="muted">{r.result.notes}</small>{/if}
							</td>
							<td>{r.prints}</td>
							<td>{fmtTime(r.last.at)}</td>
							<td><a href={`/models/${r.last.model_id}`}>model</a></td>
						</tr>
					{/each}
				</tbody>
			</table>
		{/if}
	</Panel>

	<div class="grid">
		{#each list as b (b.key)}
			<Card padding="md" data-testid={`bench-${b.key}`}>
				{#snippet header()}
					<strong>{b.name}</strong>
				{/snippet}
				<p>{b.summary}</p>
				{#if b.note}<Callout intent="warning">{b.note}</Callout>{/if}
				{#if b.params.length}
					<p class="muted">
						Default sweep {b.defaults.start}–{b.defaults.end}
						{b.unit} in steps of {b.defaults.step}; change it in the slicer.
					</p>
				{/if}
				<details>
					<summary>How to read it</summary>
					<p>{b.how_to_read}</p>
				</details>
				<div class="actions">
					<Button
						intent="primary"
						disabled={!b.model_id}
						href={`/models/${b.model_id}`}
						data-testid={`run-${b.key}`}
					>
						Open in the slicer
					</Button>
					<Button variant="minimal" disabled={!b.model_id} href={`/models/${b.model_id}/details`}>
						Details
					</Button>
				</div>
			</Card>
		{/each}
	</div>
</Page>

<style>
	.combo {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr));
		gap: 0.75rem;
		margin: 1rem 0;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(20rem, 1fr));
		gap: 1rem;
		margin-top: 1rem;
	}
	.actions {
		margin-top: 0.75rem;
	}
	.results {
		border-collapse: collapse;
		width: 100%;
	}
	.results th,
	.results td {
		text-align: left;
		padding: 0.3rem 0.75rem 0.3rem 0;
		border-bottom: 1px solid var(--tr-border, #ddd);
		vertical-align: top;
	}
	.muted {
		opacity: 0.7;
		font-size: 0.85em;
	}
	small.muted {
		display: block;
	}
	.err {
		color: var(--tr-danger, #b00020);
	}
	details {
		margin-top: 0.5rem;
		font-size: 0.9em;
	}
</style>
