<script lang="ts">
	import { Badge, Button, SearchField, SegmentedControl, Tree } from '@ruckc/truss-ui';
	import SettingControl from './SettingControl.svelte';
	import {
		LEVELS,
		SCOPES,
		buildTree,
		filterEntries,
		groupEntries,
		inNode,
		sameValue,
		type Catalog,
		type Level,
		type Raw,
		type Scope,
		type Values
	} from './catalog';
	import { settingsApi } from './settingsApi';

	/**
	 * Cura-style custom settings: search, category tree, visibility level, per-setting controls with modified
	 * markers and reset. `values` holds the explicit settings (per-job overrides, or a fragment's content);
	 * `baseline` is what applies when a key is not in `values`.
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

	let catalog = $state<Catalog | null>(null);
	let loadError = $state('');
	let query = $state('');
	let level = $state<Level>('basic');
	let pickedScope = $state<Scope>('process');
	let node = $state('all');
	let expanded = $state<string[]>([]);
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
			? filterEntries(catalog, { scope: activeScope, level, query, modified: modifiedKeys })
			: []
	);
	const tree = $derived(buildTree(entries, modifiedKeys));
	const shown = $derived(entries.filter((e) => inNode(e, node, modifiedKeys)));
	const groups = $derived(groupEntries(shown));
	const totalModified = $derived(modifiedKeys.size);

	// Keep the selected tree node valid as the filter changes.
	$effect(() => {
		const ids: string[] = [];
		const walk = (ns: { id: string; children?: { id: string }[] }[]) =>
			ns.forEach((n) => {
				ids.push(n.id);
				walk(n.children ?? []);
			});
		walk(tree);
		if (!ids.includes(node)) node = 'all';
	});

	// Back to the top whenever the filter changes.
	$effect(() => {
		void [node, query, level, activeScope];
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
</script>

<section class="panel" aria-label="Custom settings">
	<div class="bar">
		<SearchField
			aria-label="Search settings"
			placeholder="Search settings"
			bind:value={query}
			fieldAttrs={{ style: 'flex: 1; min-width: 12rem' }}
		/>
		<SegmentedControl
			label="Visibility"
			options={LEVELS}
			value={level}
			onchange={(v) => (level = v as Level)}
		/>
		{#if !scope}
			<SegmentedControl
				label="Scope"
				options={SCOPES}
				value={pickedScope}
				onchange={(v) => (pickedScope = v as Scope)}
			/>
		{/if}
		<Badge intent={totalModified ? 'primary' : 'neutral'}>{totalModified} modified</Badge>
		<Button variant="tonal" size="sm" disabled={!totalModified} onclick={resetAll}>
			Reset all
		</Button>
	</div>
	{#each errors as e (e)}<p class="err" role="alert">{e}</p>{/each}
	{#if loadError}
		<p class="err" role="alert">Could not load the settings catalog: {loadError}</p>
	{:else if !catalog}
		<p class="note">Loading settings...</p>
	{:else}
		<div class="body" style:max-height={maxHeight}>
			<nav class="tree" aria-label="Setting categories">
				<Tree label="Categories" nodes={tree} bind:selected={node} bind:expanded />
			</nav>
			<div class="list" bind:this={listEl}>
				{#each groups as g (g.title)}
					<h4>{g.title}</h4>
					{#each g.items as e (e.key)}
						<SettingControl
							entry={e}
							value={values[e.key] ?? baseline[e.key]}
							baseline={baseline[e.key]}
							modified={isModified(e.key)}
							onchange={(v) => change(e.key, v)}
							onreset={() => reset(e.key)}
						/>
					{/each}
				{:else}
					<p class="note">No settings match{query ? ` "${query}"` : ''} at the {level} level.</p>
				{/each}
			</div>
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
	.body {
		display: grid;
		grid-template-columns: minmax(11rem, 15rem) minmax(0, 1fr);
		gap: 0.75rem;
		overflow: hidden;
	}
	.list {
		container-type: inline-size;
	}
	.tree,
	.list {
		overflow: auto;
		min-height: 0;
	}
	.tree {
		border-right: 1px solid color-mix(in srgb, currentColor 15%, transparent);
		padding-right: 0.4rem;
	}
	h4 {
		margin: 0.8rem 0 0.2rem;
		font-size: 0.8rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		opacity: 0.7;
	}
	h4:first-child {
		margin-top: 0;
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
	@media (max-width: 800px) {
		.body {
			grid-template-columns: 1fr;
		}
		.tree {
			max-height: 10rem;
			border-right: 0;
		}
	}
</style>
