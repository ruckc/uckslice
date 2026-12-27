<script lang="ts">
	import { goto, beforeNavigate } from '$app/navigation';
	import { page } from '$app/state';
	import {
		Badge,
		Button,
		Callout,
		ConfirmPopover,
		Dialog,
		Input,
		MenuButton,
		Page,
		Select,
		Tabs,
		toasts,
		type MenuEntry
	} from '@ruckc/truss-ui';
	import { profileApi, type Composed, type FragmentDoc } from '../../../lib/profileApi';
	import SettingsPanel from '../../../lib/settings/SettingsPanel.svelte';
	import { sameValue, type Raw, type Scope, type Values } from '../../../lib/settings/catalog';
	import {
		ApiError,
		derivedApi,
		settingsApi,
		type Derived
	} from '../../../lib/settings/settingsApi';

	/**
	 * Profiles as in OrcaSlicer: Printer, Filament and Process, each a preset with Orca's pages of settings.
	 * Behind it uckslice keeps layered fragments (shared defaults < printer < nozzle, and filament < printer's
	 * filament); here you edit the values as they apply, and "Applies to" says where a change is kept. A setting
	 * already set for something more specific stays there. Paths: /profiles/printer, /profiles/filament,
	 * /profiles/process (/profiles and the old /profiles/derived land on Process).
	 * Saved profiles (made with "Save as new profile" on a model's Slice tab) are under Process.
	 */
	type Kind = 'printer' | 'filament' | 'process';
	const KINDS: Kind[] = ['printer', 'filament', 'process'];
	const SCOPE: Record<Kind, Scope> = {
		printer: 'machine',
		filament: 'filament',
		process: 'process'
	};
	const NOZZLES = ['0.2', '0.4', '0.6', '0.8'];

	const kind = $derived<Kind>(
		KINDS.includes(page.params.kind as Kind) ? (page.params.kind as Kind) : 'process'
	);
	$effect(() => {
		if (page.params.kind !== kind) void goto(`/profiles/${kind}`, { replaceState: true });
	});

	let printers = $state<{ id: string; name: string; nozzles?: (string | number)[] }[]>([]);
	let fragmentIds = $state<string[]>([]);
	// materials created here (no baked-in default; deleting removes them) and every material's name and notes
	let customIds = $state<string[]>([]);
	let filamentInfo = $state<
		Record<string, { label: string; notes: string | null; abrasive: boolean }>
	>({});
	const filamentLabel = (id: string) => filamentInfo[id]?.label ?? id.toUpperCase();
	let creatingMaterial = $state(false);
	let deletingMaterial = $state(false);
	let materialName = $state('');
	let printer = $state<string | null>(null);
	let nozzle = $state<string | null>('0.4');
	let filament = $state<string | null>('pla');
	let target = $state<string | null>(null);
	let docs = $state<Record<string, FragmentDoc>>({});
	let values = $state<Values>({});
	let composed = $state<Composed | null>(null);
	let saveErrors = $state<string[]>([]);
	let busy = $state(false);
	let loadError = $state('');

	// saved (derived) profiles, under Process
	let saved = $state<Derived[]>([]);
	let profile = $state<string>(''); // '' = the standard profile; else a saved profile's id
	let overrides = $state<Values>({});
	let savedBaseline = $state<Values>({});
	let renaming = $state(false);
	let cloning = $state(false);
	let newName = $state('');

	const printerName = (id: string | null) => printers.find((p) => p.id === id)?.name ?? id ?? '';
	const filaments = $derived(
		fragmentIds.filter((i) => /^filaments\/[^/]+$/.test(i)).map((i) => i.split('/')[1])
	);
	const nozzles = $derived.by(() => {
		const n = printers.find((p) => p.id === printer)?.nozzles?.map(String);
		return n?.length ? n : NOZZLES;
	});
	const current = $derived(saved.find((d) => d.id === profile) ?? null);

	async function loadAll() {
		try {
			const [ps, fr, listing] = await Promise.all([
				fetch('/api/printers').then((r) => (r.ok ? r.json() : [])),
				profileApi.fragments(),
				fetch('/api/profiles')
					.then((r) => (r.ok ? r.json() : {}))
					.catch(() => ({})) as Promise<{
					filament_info?: { id: string; label: string; notes: string | null; abrasive: boolean }[];
				}>
			]);
			printers = ps;
			fragmentIds = fr.map((f) => f.id);
			customIds = fr.filter((f) => (f as { custom?: boolean }).custom).map((f) => f.id);
			filamentInfo = Object.fromEntries(
				(
					(listing.filament_info ?? []) as {
						id: string;
						label: string;
						notes: string | null;
						abrasive: boolean;
					}[]
				).map((f) => [f.id, f])
			);
			printer ??= ps[0]?.id ?? 'ender5';
			loadError = '';
		} catch (e) {
			loadError = e instanceof Error ? e.message : String(e);
		}
		saved = await derivedApi.list().catch(() => []);
	}
	$effect(() => {
		void loadAll();
	});

	// the layers that make up this preset, shared first (later ones win)
	const chain = $derived.by(() => {
		const p = printer ?? '';
		const n = nozzle ?? '';
		const f = filament ?? '';
		const ids =
			kind === 'printer'
				? ['base/machine', `printers/${p}/machine`, `nozzles/${n}/machine`]
				: kind === 'process'
					? ['base/process', `printers/${p}/process`, `nozzles/${n}/process`]
					: ['base/filament', `filaments/${f}`, `printers/${p}/filaments/${f}`];
		return ids.filter((i) => fragmentIds.includes(i));
	});
	/** where a change can be kept, most specific first */
	const targets = $derived.by(() => {
		const p = printerName(printer);
		const F = (filament ?? '').toUpperCase();
		const all =
			kind === 'printer'
				? [
						{ value: `printers/${printer}/machine`, label: `${p} (any nozzle)` },
						{
							value: `nozzles/${nozzle}/machine`,
							label: `Every printer with a ${nozzle} mm nozzle`
						},
						{ value: 'base/machine', label: 'Every printer' }
					]
				: kind === 'process'
					? [
							{ value: `printers/${printer}/process`, label: `${p}, any nozzle` },
							{
								value: `nozzles/${nozzle}/process`,
								label: `The ${nozzle} mm nozzle on every printer`
							},
							{ value: 'base/process', label: 'Every printer and nozzle' }
						]
					: [
							{
								value: `printers/${printer}/filaments/${filament}`,
								label: `${F} on the ${p} only`
							},
							{ value: `filaments/${filament}`, label: `${F} on every printer` },
							{ value: 'base/filament', label: 'Every filament' }
						];
		return all.filter((t) => chain.includes(t.value));
	});
	$effect(() => {
		if (!targets.some((t) => t.value === target)) target = targets[0]?.value ?? null;
	});

	const settingKey = (k: string) => !k.startsWith('_') && k !== 'type' && k !== 'name';
	function merge(pick: (d: FragmentDoc) => Record<string, unknown>): Values {
		const out: Values = {};
		for (const id of chain) {
			const d = docs[id];
			if (!d) continue;
			for (const [k, v] of Object.entries(pick(d))) if (settingKey(k)) out[k] = v as Raw;
		}
		return out;
	}
	const loaded = $derived(chain.length > 0 && chain.every((id) => docs[id]));
	const original = $derived(loaded ? merge((d) => d.content) : {});
	const defaults = $derived(loaded ? merge((d) => d.default) : {});
	const changed = $derived(
		[...new Set([...Object.keys(values), ...Object.keys(original)])].filter(
			(k) => !sameValue(values[k], original[k])
		)
	);
	const dirty = $derived(profile ? false : changed.length > 0);

	async function loadDocs(ids: string[]) {
		const got = await Promise.all(ids.map((id) => profileApi.fragment(id)));
		docs = { ...docs, ...Object.fromEntries(got.map((d) => [d.id, d])) };
	}
	$effect(() => {
		const missing = chain.filter((id) => !docs[id]);
		if (missing.length) void loadDocs(missing);
	});
	// a new preset (or saved changes) starts from its values as they apply
	let shownKey = '';
	$effect(() => {
		const key = `${kind}|${chain.join(',')}|${loaded}`;
		if (key === shownKey || !loaded) return;
		shownKey = key;
		values = structuredClone($state.snapshot(original)) as Values;
		saveErrors = [];
	});

	/** in words, for the note under Save */
	function layerLabel(id: string): string {
		const [k, a, b, c] = id.split('/');
		if (k === 'base') return 'every printer';
		if (k === 'nozzles') return `the ${a} mm nozzle on every printer`;
		if (k === 'filaments') return `${a.toUpperCase()} on every printer`;
		if (k === 'printers' && b === 'filaments')
			return `${c.toUpperCase()} on the ${printerName(a)} only`;
		return printerName(a);
	}
	/** changes that stay with a more specific layer than "Applies to" (where the setting is already set) */
	const elsewhere = $derived.by(() => {
		if (!loaded || !dirty) return [] as { key: string; where: string }[];
		const ti = Math.max(0, chain.indexOf(target ?? ''));
		const out: { key: string; where: string }[] = [];
		for (const k of changed) {
			if (values[k] !== undefined && sameValue(values[k], defaults[k])) continue;
			let at = ti;
			chain.forEach((id, i) => {
				if (i > at && k in docs[id].content) at = i;
			});
			if (at !== ti) out.push({ key: k, where: layerLabel(chain[at]) });
		}
		return out;
	});
	let catalogLabels = $state<Record<string, string>>({});
	$effect(() => {
		settingsApi
			.catalog()
			.then(
				(c) =>
					(catalogLabels = Object.fromEntries(
						Object.values(c.settings).map((e) => [e.key, e.label])
					))
			)
			.catch(() => {});
	});

	/** each changed setting into the fragment that keeps it: back to the default everywhere, or into the chosen
	 * layer unless a more specific one already sets it */
	function plan(): Record<string, Record<string, unknown>> {
		const drafts: Record<string, Record<string, unknown>> = {};
		const draft = (id: string) =>
			(drafts[id] ??= structuredClone($state.snapshot(docs[id].content)) as Record<
				string,
				unknown
			>);
		const ti = Math.max(0, chain.indexOf(target ?? ''));
		for (const k of changed) {
			const v = values[k];
			if (v !== undefined && sameValue(v, defaults[k])) {
				for (const id of chain) {
					const d = docs[id];
					const dv = d.default[k] as Raw | undefined;
					if (sameValue(d.content[k] as Raw | undefined, dv)) continue;
					if (dv === undefined) delete draft(id)[k];
					else draft(id)[k] = dv;
				}
				continue;
			}
			let at = ti;
			chain.forEach((id, i) => {
				if (i > at && k in docs[id].content) at = i;
			});
			if (v === undefined) delete draft(chain[at])[k];
			else draft(chain[at])[k] = v;
		}
		return drafts;
	}

	const combo = $derived({
		printer: printer ?? '',
		nozzle: nozzle ?? '',
		filament: filament ?? 'pla',
		brick: false
	});
	// live check of the preset with the unsaved changes
	$effect(() => {
		if (!loaded || profile) return;
		void changed.length;
		const c = combo;
		const drafts = plan();
		const t = setTimeout(async () => {
			composed = await profileApi
				.validate(c, drafts)
				.catch((e) => ({ ok: false, errors: [String(e.message)], warnings: [] }));
		}, 300);
		return () => clearTimeout(t);
	});
	const status = $derived(composed?.status?.[SCOPE[kind]] ?? null);

	async function save() {
		const drafts = plan();
		busy = true;
		saveErrors = [];
		try {
			const check = await profileApi.validate(combo, drafts);
			if (!check.ok) {
				saveErrors = check.errors;
				return;
			}
			for (const [id, content] of Object.entries(drafts)) {
				const r = await profileApi.save(id, content);
				if (!r.ok) {
					saveErrors = r.errors;
					return;
				}
			}
			const n = changed.length;
			docs = {};
			shownKey = '';
			await loadAll();
			toasts.success(`Saved ${n} setting${n === 1 ? '' : 's'}`);
		} finally {
			busy = false;
		}
	}
	function discard() {
		values = structuredClone($state.snapshot(original)) as Values;
		saveErrors = [];
	}
	beforeNavigate((nav) => {
		if (dirty && !confirm('Discard your unsaved profile changes?')) nav.cancel();
	});

	// saved profiles
	$effect(() => {
		const d = current;
		if (!d) return;
		overrides = structuredClone($state.snapshot(d.overrides)) as Values;
		saveErrors = [];
		const c = d.effective_combo;
		if (c?.printer) printer = c.printer;
		if (c?.nozzle) nozzle = c.nozzle;
		if (c?.filament) filament = c.filament;
		settingsApi
			.baseline(
				{
					printer: c?.printer ?? printer ?? 'ender5',
					nozzle: c?.nozzle ?? nozzle ?? '0.4',
					filament: c?.filament ?? filament ?? 'pla',
					brick: d.brick_layers
				},
				d.parent
			)
			.then((b) => (savedBaseline = b))
			.catch(() => (savedBaseline = {}));
	});
	const savedDirty = $derived(
		!!current && JSON.stringify(overrides) !== JSON.stringify(current.overrides)
	);
	const fail = (e: unknown) =>
		toasts.danger(e instanceof ApiError ? e.errors.join('; ') : String(e));
	async function saveProfile() {
		if (!current) return;
		busy = true;
		try {
			await derivedApi.update(current.id, { overrides: $state.snapshot(overrides) as Values });
			saved = await derivedApi.list();
			toasts.success(`Saved “${current.name}”`);
		} catch (e) {
			saveErrors = e instanceof ApiError ? e.errors : [String(e)];
		} finally {
			busy = false;
		}
	}
	async function rename() {
		if (!current) return;
		try {
			await derivedApi.update(current.id, { name: newName.trim() });
			renaming = false;
			saved = await derivedApi.list();
		} catch (e) {
			fail(e);
		}
	}
	async function clone() {
		if (!current) return;
		try {
			const d = await derivedApi.clone(current.id, newName.trim());
			cloning = false;
			saved = await derivedApi.list();
			profile = d.id;
		} catch (e) {
			fail(e);
		}
	}
	async function remove() {
		if (!current) return;
		try {
			await derivedApi.remove(current.id);
			toasts.success(`Deleted “${current.name}”`);
			profile = '';
			saved = await derivedApi.list();
		} catch (e) {
			fail(e);
		}
	}
	/** a new material starts as a copy of the one selected; its id comes from the name */
	const materialId = $derived(
		materialName
			.trim()
			.toLowerCase()
			.replace(/\+/g, '-plus')
			.replace(/[^a-z0-9]+/g, '-')
			.replace(/^-+|-+$/g, '')
	);
	async function createMaterial() {
		const id = materialId;
		if (!id || !filament) return;
		if (filaments.includes(id)) return toasts.danger(`A material called ${id} already exists`);
		busy = true;
		try {
			const from = (await profileApi.fragment(`filaments/${filament}`)).content;
			const r = await profileApi.save(`filaments/${id}`, {
				...from,
				_label: materialName.trim(),
				_status: 'untuned',
				_notes: `Copied from ${filamentLabel(filament)}; adjust temperatures, fan and speed for this material.`
			});
			if (!r.ok) return toasts.danger(r.errors.join('; '));
			creatingMaterial = false;
			await loadAll();
			filament = id;
			toasts.success(`Added ${materialName.trim()}`);
		} catch (e) {
			fail(e);
		} finally {
			busy = false;
		}
	}
	async function deleteMaterial() {
		if (!filament) return;
		const name = filamentLabel(filament);
		try {
			await profileApi.revert(`filaments/${filament}`);
			deletingMaterial = false;
			filament = 'pla';
			await loadAll();
			toasts.success(`Deleted ${name}`);
		} catch (e) {
			fail(e);
		}
	}
	const isCustom = $derived(!!filament && customIds.includes(`filaments/${filament}`));
	const materialItems = $derived<MenuEntry[]>([
		{
			label: 'New material…',
			icon: 'plus',
			onselect: () => {
				materialName = '';
				creatingMaterial = true;
			}
		},
		{ divider: true },
		{
			label: 'Delete material…',
			icon: 'trash',
			danger: true,
			disabled: !isCustom,
			tooltip: isCustom ? undefined : 'Built-in materials can be edited but not deleted',
			onselect: () => (deletingMaterial = true)
		}
	]);

	const profileItems = $derived<MenuEntry[]>([
		{
			label: 'Rename…',
			onselect: () => {
				newName = current?.name ?? '';
				renaming = true;
			}
		},
		{
			label: 'Duplicate…',
			onselect: () => {
				newName = `${current?.name ?? ''} copy`;
				cloning = true;
			}
		}
	]);

	const tabs = [
		{ id: 'printer', label: 'Printer' },
		{ id: 'filament', label: 'Filament' },
		{ id: 'process', label: 'Process' }
	];
	const lockedPickers = $derived(dirty || savedDirty);
</script>

<Page title="Profiles" subtitle="Printer, filament and process settings, as in OrcaSlicer">
	{#if loadError}<Callout intent="danger" title="Could not load the profiles">
			{loadError}
		</Callout>{/if}
	<Tabs
		{tabs}
		value={kind}
		label="Profile type"
		panel={false}
		onchange={(t) => goto(`/profiles/${t}`)}
	/>

	<div class="pickers">
		{#if kind === 'process'}
			<Select
				label="Profile"
				options={[
					{ value: '', label: 'Standard' },
					...saved.map((d) => ({ value: d.id, label: d.name }))
				]}
				value={profile}
				disabled={lockedPickers}
				onchange={(v: string | null) => (profile = v ?? '')}
			/>
		{/if}
		<Select
			label="Printer"
			options={printers.map((p) => ({ value: p.id, label: p.name }))}
			bind:value={printer}
			disabled={lockedPickers || !!current?.effective_combo?.printer}
		/>
		{#if kind !== 'filament'}
			<Select
				label="Nozzle"
				options={nozzles.map((n) => ({ value: n, label: `${n} mm` }))}
				bind:value={nozzle}
				disabled={lockedPickers || !!current?.effective_combo?.nozzle}
			/>
		{/if}
		{#if kind === 'filament'}
			<Select
				label="Filament"
				options={filaments.map((f) => ({ value: f, label: filamentLabel(f) }))}
				bind:value={filament}
				disabled={lockedPickers}
			/>
			<MenuButton
				label="Material actions"
				icon="more"
				iconOnly
				variant="minimal"
				items={materialItems}
			/>
		{/if}
		{#if current}
			<div class="actions">
				<MenuButton label="Profile actions" variant="tonal" items={profileItems} />
				<ConfirmPopover
					intent="danger"
					confirmLabel="Delete"
					message={current.children?.length
						? `“${current.name}” is the base of ${current.children.join(', ')}; delete those first.`
						: `Delete “${current.name}”?`}
					onconfirm={remove}
				>
					{#snippet trigger(props)}
						<Button variant="minimal" intent="danger" {...props}>Delete</Button>
					{/snippet}
				</ConfirmPopover>
			</div>
		{:else if status && status !== 'verified'}
			<Badge intent="warning" title={status}>Not yet proven on a print</Badge>
		{/if}
	</div>
	{#if kind === 'filament' && filament && filamentInfo[filament]?.notes}
		<Callout intent={filamentInfo[filament].abrasive ? 'warning' : 'neutral'}>
			{filamentInfo[filament].notes}
		</Callout>
	{/if}
	{#if lockedPickers}
		<p class="note">Save or discard your changes to switch presets.</p>
	{/if}

	{#if current}
		<Callout intent="primary">
			A saved profile keeps only the settings you change, on top of {current.parent
				? `“${saved.find((d) => d.id === current.parent)?.name ?? current.parent}”`
				: 'the standard profile'}. Pick it under Custom settings on a model's Slice tab.
		</Callout>
		<SettingsPanel
			bind:values={overrides}
			baseline={savedBaseline}
			mode="overrides"
			errors={saveErrors}
			maxHeight="60vh"
		/>
		<div class="savebar">
			<span class="grow">
				{Object.keys(overrides).length} setting{Object.keys(overrides).length === 1 ? '' : 's'} differ
				from the base
			</span>
			<Button
				variant="tonal"
				disabled={!savedDirty || busy}
				onclick={() => (overrides = structuredClone($state.snapshot(current.overrides)) as Values)}
			>
				Discard
			</Button>
			<Button intent="primary" disabled={!savedDirty || busy} onclick={saveProfile}>Save</Button>
		</div>
	{:else if loaded}
		<SettingsPanel
			bind:values
			baseline={defaults}
			mode="document"
			scope={SCOPE[kind]}
			errors={saveErrors}
			maxHeight="60vh"
		/>
		<div class="savebar">
			<span class="grow">
				{#if dirty}
					{changed.length} unsaved change{changed.length === 1 ? '' : 's'}
				{:else}
					No unsaved changes
				{/if}
				{#if composed && !composed.ok}
					· <span class="err">
						{composed.errors.length} problem{composed.errors.length === 1 ? '' : 's'}
					</span>
				{/if}
			</span>
			<Select label="Applies to" options={targets} bind:value={target} disabled={!dirty} />
			<Button variant="tonal" disabled={!dirty || busy} onclick={discard}>Discard</Button>
			<Button intent="primary" disabled={!dirty || busy} onclick={save}>
				{busy ? 'Saving…' : 'Save'}
			</Button>
		</div>
		{#each elsewhere as e (e.key)}
			<p class="note">
				{catalogLabels[e.key] ?? e.key} is already set for {e.where}, so it is changed there.
			</p>
		{/each}
		{#if composed && (composed.errors.length || composed.warnings.length)}
			<div class="msgs" aria-live="polite">
				{#each composed.errors as e (e)}<p class="err">{e}</p>{/each}
				{#each composed.warnings as w (w)}<p class="warn">{w}</p>{/each}
			</div>
		{/if}
	{:else if !loadError}
		<p class="note">Loading…</p>
	{/if}
</Page>

<Dialog bind:open={creatingMaterial} title="New material" size="sm">
	<p>Starts as a copy of {filament ? filamentLabel(filament) : 'the selected material'}.</p>
	<Input label="Name" placeholder="e.g. Overture PLA+" bind:value={materialName} />
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (creatingMaterial = false)}>Cancel</Button>
		<Button intent="primary" icon="plus" onclick={createMaterial} disabled={!materialId || busy}>
			Add
		</Button>
	{/snippet}
</Dialog>
<Dialog bind:open={deletingMaterial} title="Delete material" size="sm">
	<p>
		Delete {filament ? filamentLabel(filament) : ''}? Jobs already sliced with it keep their G-code.
	</p>
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (deletingMaterial = false)}>Cancel</Button>
		<Button intent="danger" icon="trash" onclick={deleteMaterial}>Delete</Button>
	{/snippet}
</Dialog>
<Dialog bind:open={renaming} title="Rename profile" size="sm">
	<Input label="Name" bind:value={newName} />
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (renaming = false)}>Cancel</Button>
		<Button onclick={rename} disabled={!newName.trim()}>Rename</Button>
	{/snippet}
</Dialog>
<Dialog bind:open={cloning} title="Duplicate profile" size="sm">
	<Input label="New name" bind:value={newName} />
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (cloning = false)}>Cancel</Button>
		<Button onclick={clone} disabled={!newName.trim()}>Duplicate</Button>
	{/snippet}
</Dialog>

<style>
	.pickers {
		display: flex;
		flex-wrap: wrap;
		gap: 1rem;
		align-items: end;
		margin: 1rem 0 0.5rem;
	}
	.pickers > :global(.tr-field) {
		min-width: 12rem;
	}
	.actions {
		display: flex;
		gap: 0.5rem;
		align-items: center;
	}
	.savebar {
		position: sticky;
		bottom: 0;
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		align-items: end;
		padding: 0.75rem 0;
		margin-top: 0.5rem;
		background: var(--tr-surface, #fafbfc);
		border-top: 1px solid color-mix(in srgb, currentColor 12%, transparent);
	}
	.savebar :global(.tr-field) {
		min-width: 16rem;
	}
	.grow {
		flex: 1;
		align-self: center;
	}
	.msgs p {
		margin: 0.15rem 0;
		font-size: 0.85rem;
	}
	.err {
		color: #c62828;
	}
	.warn {
		color: #b26a00;
	}
	.note {
		margin: 0;
		opacity: 0.7;
		font-size: 0.85rem;
	}
</style>
