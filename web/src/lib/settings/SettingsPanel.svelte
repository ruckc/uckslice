<script lang="ts">
	import { Button, SearchField, SegmentedControl, Tabs } from '@ruckc/truss-ui';
	import SettingControl from './SettingControl.svelte';
	import {
		LEVELS,
		SCOPES,
		filterEntries,
		sameValue,
		type Catalog,
		type CatalogEntry,
		type Level,
		type Raw,
		type Scope,
		type Values
	} from './catalog';
	import { settingsApi } from './settingsApi';

	/**
	 * Settings organized as in OrcaSlicer: its pages as tabs (Quality, Strength, Speed, Support, Others; Filament,
	 * Cooling; Basic information, Extruder, Machine G-code...), its option groups as sections, a search across all
	 * of them, and a Basic / Advanced / Expert visibility switch. `values` holds the explicit settings (per-job
	 * overrides, or a profile's values); `baseline` is what applies when a key is not in `values` (the default).
	 *  - mode "overrides": setting a value equal to the baseline removes the override; reset deletes it.
	 *  - mode "document":  values are kept as typed; reset restores the baseline value (or deletes the key).
	 */
	let {
		values = $bindable({}),
		baseline = {},
		mode = 'overrides',
		scope = undefined,
		maxHeight = '34rem',
		errors = []
	}: {
		values?: Values;
		baseline?: Values;
		mode?: 'overrides' | 'document';
		scope?: Scope; // fixed scope (hides the scope switch)
		maxHeight?: string;
		errors?: string[];
	} = $props();

	// pages that don't apply to uckslice's single-extruder printers, or aren't settings
	const HIDDEN = new Set(['Dependencies', 'Multimaterial']);
	const CHANGED = '__changed';

	let catalog = $state<Catalog | null>(null);
	let loadError = $state('');
	let query = $state('');
	let level = $state<Level>('basic');
	let pickedScope = $state<Scope>('process');
	let page = $state('');
	let listEl = $state<HTMLElement>();
	const activeScope = $derived<Scope>(scope ?? pickedScope);

	$effect(() => {
		settingsApi
			.catalog()
			.then((c) => (catalog = c))
			.catch((e) => (loadError = e.message));
	});

	const same = (key: string) => sameValue(values[key], baseline[key]);
	const isModified = (key: string) => key in values && (mode === 'document' ? !same(key) : true);
	const modifiedKeys = $derived(new Set(Object.keys(values).filter(isModified)));
	const entries = $derived(
		catalog
			? filterEntries(catalog, {
					scope: activeScope,
					level,
					query,
					modified: modifiedKeys
				}).filter((e) => !HIDDEN.has(e.category))
			: []
	);
	// Orca's pages in its own order (the catalog is ordered as Orca's tabs)
	const pages = $derived([...new Set(entries.map((e) => e.category))]);
	const changedCount = $derived(entries.filter((e) => modifiedKeys.has(e.key)).length);
	const tabs = $derived([
		...pages.map((p) => ({ id: p, label: p })),
		...(changedCount ? [{ id: CHANGED, label: `Changed (${changedCount})` }] : [])
	]);
	$effect(() => {
		if (page !== CHANGED && !pages.includes(page)) page = pages[0] ?? '';
		if (page === CHANGED && !changedCount) page = pages[0] ?? '';
	});

	/** sections to show: a search shows matches from every page, under the page's name */
	const sections = $derived.by(() => {
		const searching = query.trim() !== '';
		const shown = searching
			? entries
			: page === CHANGED
				? entries.filter((e) => modifiedKeys.has(e.key))
				: entries.filter((e) => e.category === page);
		const out: { title: string; items: CatalogEntry[] }[] = [];
		for (const e of shown) {
			const title = searching || page === CHANGED ? `${e.category} · ${e.group}` : e.group;
			let s = out.find((x) => x.title === title);
			if (!s) out.push((s = { title, items: [] }));
			s.items.push(e);
		}
		return out;
	});

	// back to the top whenever what's shown changes
	$effect(() => {
		void [page, query, level, activeScope];
		if (listEl) listEl.scrollTop = 0;
	});

	function change(key: string, v: Raw) {
		if (mode === 'overrides' && baseline[key] !== undefined && sameValue(v, baseline[key]))
			delete values[key];
		else values[key] = v;
	}
	function reset(key: string) {
		if (mode === 'document' && baseline[key] !== undefined)
			values[key] = structuredClone($state.snapshot(baseline[key]));
		else delete values[key];
	}
	function resetAll() {
		for (const k of [...modifiedKeys]) reset(k);
	}
	const scopeOptions = SCOPES.map((s) => (s.value === 'machine' ? { ...s, label: 'Printer' } : s));
</script>

<section class="panel" aria-label="Settings">
	<div class="bar">
		{#if !scope}
			<SegmentedControl
				label="Settings for"
				options={scopeOptions}
				value={pickedScope}
				onchange={(v) => (pickedScope = v as Scope)}
			/>
		{/if}
		<SearchField
			aria-label="Search settings"
			placeholder="Search settings"
			bind:value={query}
			fieldAttrs={{ style: 'flex: 1; min-width: 12rem' }}
		/>
		<SegmentedControl
			label="Show"
			options={LEVELS}
			value={level}
			onchange={(v) => (level = v as Level)}
		/>
		<Button variant="minimal" size="sm" disabled={!modifiedKeys.size} onclick={resetAll}>
			Reset all
		</Button>
	</div>
	{#each errors as e (e)}<p class="err" role="alert">{e}</p>{/each}
	{#if loadError}
		<p class="err" role="alert">Could not load the settings: {loadError}</p>
	{:else if !catalog}
		<p class="note">Loading settings…</p>
	{:else}
		{#if !query.trim()}
			<Tabs {tabs} bind:value={page} label="Settings pages" panel={false} />
		{/if}
		<div class="list" bind:this={listEl} style:max-height={maxHeight}>
			{#each sections as s (s.title)}
				<section class="group" aria-label={s.title}>
					<h4>{s.title}</h4>
					{#each s.items as e (e.key)}
						<SettingControl
							entry={e}
							value={values[e.key] ?? baseline[e.key]}
							baseline={baseline[e.key]}
							modified={isModified(e.key)}
							onchange={(v) => change(e.key, v)}
							onreset={() => reset(e.key)}
						/>
					{/each}
				</section>
			{:else}
				<p class="note">
					No settings match{query ? ` “${query}”` : ''} at the {level} level{level !== 'expert'
						? ': try Advanced or Expert'
						: ''}.
				</p>
			{/each}
		</div>
	{/if}
</section>

<style>
	.panel {
		display: grid;
		gap: 0.6rem;
		min-width: 0;
	}
	.bar {
		display: flex;
		flex-wrap: wrap;
		gap: 0.6rem;
		align-items: center;
	}
	.list {
		container-type: inline-size;
		overflow: auto;
		min-height: 0;
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	.group {
		border: 1px solid color-mix(in srgb, currentColor 12%, transparent);
		border-radius: 0.5rem;
		padding: 0.25rem 0 0.4rem;
	}
	h4 {
		margin: 0;
		padding: 0.4rem 0.5rem 0.3rem;
		font-size: 0.9rem;
		font-weight: 600;
	}
	.note {
		margin: 0.5rem;
		opacity: 0.7;
		font-size: 0.9rem;
	}
	.err {
		margin: 0;
		color: #c62828;
		font-size: 0.85rem;
	}
</style>
