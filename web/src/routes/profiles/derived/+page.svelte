<script lang="ts">
	import {
		Badge,
		Button,
		ConfirmPopover,
		Dialog,
		Input,
		Page,
		Panel,
		Tag,
		toasts
	} from '@ruckc/truss-ui';
	import SettingsPanel from '../../../lib/settings/SettingsPanel.svelte';
	import type { Values } from '../../../lib/settings/catalog';
	import {
		ApiError,
		derivedApi,
		settingsApi,
		type Derived,
		type DiffRow
	} from '../../../lib/settings/settingsApi';

	let profiles = $state<Derived[]>([]);
	let selected = $state<string | null>(null);
	let diff = $state<DiffRow[]>([]);
	let against = $state('');
	let error = $state('');
	let renaming = $state(false);
	let newName = $state('');
	let cloning = $state(false);
	let cloneName = $state('');
	let editing = $state(false);
	let draft = $state<Values>({});
	let baseline = $state<Values>({});
	let saveErrors = $state<string[]>([]);

	const current = $derived(profiles.find((p) => p.id === selected) ?? null);
	const fmt = (v: string | string[] | null) =>
		v === null ? '(not set)' : Array.isArray(v) ? v.join(', ') : v;
	const combo = (p: Derived) => {
		const c = p.effective_combo;
		const parts = [c?.printer, c?.nozzle ? `${c.nozzle} mm` : null, c?.filament].filter(Boolean);
		return parts.length ? parts.join(' / ') : 'any';
	};
	const fail = (e: unknown) =>
		toasts.danger(e instanceof ApiError ? e.errors.join('; ') : String(e));

	async function refresh() {
		try {
			profiles = await derivedApi.list();
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
		if (selected && !profiles.some((p) => p.id === selected)) selected = null;
	}
	$effect(() => {
		refresh();
	});

	$effect(() => {
		const id = selected;
		diff = [];
		if (!id) return;
		derivedApi
			.diff(id)
			.then((d) => {
				diff = d.diff;
				against = `${d.against.printer} / ${d.against.nozzle} mm / ${d.against.filament}`;
			})
			.catch(fail);
	});

	async function rename() {
		if (!current) return;
		try {
			await derivedApi.update(current.id, { name: newName.trim() });
			renaming = false;
			await refresh();
		} catch (e) {
			fail(e);
		}
	}
	async function clone() {
		if (!current) return;
		try {
			const d = await derivedApi.clone(current.id, cloneName.trim());
			cloning = false;
			await refresh();
			selected = d.id;
			toasts.success(`Cloned to "${d.name}"`);
		} catch (e) {
			fail(e);
		}
	}
	async function remove() {
		if (!current) return;
		try {
			await derivedApi.remove(current.id);
			toasts.success(`Deleted "${current.name}"`);
			selected = null;
			await refresh();
		} catch (e) {
			fail(e);
		}
	}
	async function startEdit() {
		if (!current) return;
		draft = structuredClone($state.snapshot(current.overrides)) as Values;
		saveErrors = [];
		const c = current.effective_combo;
		const lst = await fetch('/api/profiles')
			.then((r) => r.json())
			.catch(() => null);
		const b = {
			printer: c?.printer ?? lst?.printers?.[0] ?? 'ender5',
			nozzle: c?.nozzle ?? '0.4',
			filament: c?.filament ?? 'pla',
			brick: current.brick_layers
		};
		baseline = await settingsApi.baseline(b, current.parent).catch(() => ({}));
		editing = true;
	}
	async function saveEdit() {
		if (!current) return;
		try {
			await derivedApi.update(current.id, { overrides: $state.snapshot(draft) as Values });
			editing = false;
			toasts.success('Saved');
			await refresh();
			selected = current.id;
			const d = await derivedApi.diff(current.id);
			diff = d.diff;
		} catch (e) {
			saveErrors = e instanceof ApiError ? e.errors : [String(e)];
		}
	}
</script>

<Page
	title="Derived profiles"
	subtitle="Named variants that store only their differences from a parent profile"
>
	<p><a href="/">Back to Slice</a> / <a href="/profiles">Fragment editor</a></p>
	{#if error}<p role="alert" class="err">Could not load derived profiles: {error}</p>{/if}
	<div class="panes">
		<Panel title="Profiles" subtitle={`${profiles.length} saved`}>
			{#if !profiles.length}
				<p class="note">
					None yet. On the Slice page choose "Custom settings" and then "Save as new profile".
				</p>
			{/if}
			<ul class="list" aria-label="Derived profiles">
				{#each profiles as p (p.id)}
					<li>
						<button
							class={p.id === selected ? 'active' : ''}
							aria-pressed={p.id === selected}
							onclick={() => (selected = p.id)}
						>
							<strong>{p.name}</strong>
							<span class="meta">
								{combo(p)}{p.parent ? ` / based on ${p.parent}` : ''}
							</span>
							<Badge>{Object.keys(p.overrides).length}</Badge>
						</button>
					</li>
				{/each}
			</ul>
		</Panel>

		<Panel title={current ? current.name : 'Details'} subtitle={current?.description || undefined}>
			{#if !current}
				<p class="note">Select a profile to see how it differs from its parent.</p>
			{:else}
				<div class="stack">
					<div class="row">
						<Tag>{current.id}</Tag>
						<Tag>{combo(current)}</Tag>
						{#if current.brick_layers}<Tag intent="primary">brick layers</Tag>{/if}
						{#if current.parent}<Tag>parent: {current.parent}</Tag>{/if}
						<Tag>depth {current.depth ?? '?'}</Tag>
					</div>
					<div class="row">
						<Button
							variant="tonal"
							onclick={() => {
								newName = current.name;
								renaming = true;
							}}
						>
							Rename
						</Button>
						<Button
							variant="tonal"
							onclick={() => {
								cloneName = `${current.name} copy`;
								cloning = true;
							}}
						>
							Clone
						</Button>
						<Button variant="tonal" onclick={startEdit}>Edit settings</Button>
						<ConfirmPopover
							intent="danger"
							confirmLabel="Delete"
							message={current.children?.length
								? `"${current.name}" is the parent of ${current.children.join(', ')}; delete or re-base those first.`
								: `Delete "${current.name}"?`}
							onconfirm={remove}
						>
							{#snippet trigger(props)}
								<Button variant="tonal" intent="danger" {...props}>Delete</Button>
							{/snippet}
						</ConfirmPopover>
					</div>
					<h4>Differences from {current.parent ? `"${current.parent}"` : 'the base profile'}</h4>
					<p class="note">Baseline values taken for {against}.</p>
					<table aria-label="Diff against parent">
						<thead><tr><th>Setting</th><th>Parent</th><th>This profile</th></tr></thead>
						<tbody>
							{#each diff as r (r.key)}
								<tr>
									<td>
										{r.label}
										<code>{r.key}</code>
									</td>
									<td class="from">{fmt(r.from)}</td>
									<td class="to">{fmt(r.to)}</td>
								</tr>
							{:else}
								<tr><td colspan="3" class="note">No overrides: identical to its parent.</td></tr>
							{/each}
						</tbody>
					</table>
				</div>
			{/if}
		</Panel>
	</div>
</Page>

<Dialog bind:open={renaming} title="Rename profile" size="sm">
	<Input label="Name" bind:value={newName} />
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (renaming = false)}>Cancel</Button>
		<Button onclick={rename} disabled={!newName.trim()}>Rename</Button>
	{/snippet}
</Dialog>
<Dialog bind:open={cloning} title="Clone profile" size="sm">
	<Input label="New name" bind:value={cloneName} />
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (cloning = false)}>Cancel</Button>
		<Button onclick={clone} disabled={!cloneName.trim()}>Clone</Button>
	{/snippet}
</Dialog>
<Dialog bind:open={editing} title={`Edit settings: ${current?.name ?? ''}`} size="xl">
	<SettingsPanel bind:values={draft} {baseline} mode="overrides" errors={saveErrors} />
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (editing = false)}>Cancel</Button>
		<Button onclick={saveEdit}>Save</Button>
	{/snippet}
</Dialog>

<style>
	.panes {
		display: grid;
		grid-template-columns: minmax(16rem, 22rem) minmax(0, 1fr);
		gap: 1rem;
		align-items: start;
	}
	@media (max-width: 900px) {
		.panes {
			grid-template-columns: 1fr;
		}
	}
	.list {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.3rem;
	}
	.list button {
		width: 100%;
		display: grid;
		grid-template-columns: 1fr auto;
		text-align: left;
		gap: 0.1rem 0.5rem;
		padding: 0.5rem 0.7rem;
		border: 1px solid color-mix(in srgb, currentColor 18%, transparent);
		border-radius: 0.5rem;
		background: transparent;
		color: inherit;
		cursor: pointer;
	}
	.list button.active {
		border-color: var(--tr-color-primary, #3b82f6);
		background: color-mix(in srgb, var(--tr-color-primary, #3b82f6) 10%, transparent);
	}
	.meta {
		grid-column: 1;
		font-size: 0.78rem;
		opacity: 0.7;
	}
	.stack {
		display: grid;
		gap: 0.7rem;
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		align-items: center;
	}
	h4 {
		margin: 0.4rem 0 0;
	}
	table {
		border-collapse: collapse;
		width: 100%;
		font-size: 0.88rem;
	}
	th,
	td {
		text-align: left;
		padding: 0.35rem 0.5rem;
		border-bottom: 1px solid color-mix(in srgb, currentColor 12%, transparent);
	}
	code {
		display: block;
		font-size: 0.7rem;
		opacity: 0.55;
	}
	.from {
		opacity: 0.7;
		text-decoration: line-through;
	}
	.to {
		font-weight: 600;
	}
	.note {
		margin: 0;
		opacity: 0.7;
		font-size: 0.85rem;
	}
	.err {
		color: #c62828;
	}
</style>
