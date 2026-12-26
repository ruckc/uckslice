<script lang="ts">
	import { Badge, Button, Checkbox, Dialog, Input, Select, toasts } from '@ruckc/truss-ui';
	import SettingsPanel from './SettingsPanel.svelte';
	import { ApiError, derivedApi, settingsApi, type Derived, type Validation } from './settingsApi';
	import type { Values } from './catalog';

	/** Slice-page block: derived-profile picker + per-job custom settings (overrides). */
	let {
		printer,
		nozzle,
		filament,
		brick = false,
		overrides = $bindable({}),
		derivedId = $bindable(null),
		onslice
	}: {
		printer: string | null;
		nozzle: number | string | null;
		filament: string | null;
		brick?: boolean;
		overrides?: Values;
		derivedId?: string | null;
		/** slice with these settings, from the Custom settings dialog */
		onslice?: () => void;
	} = $props();

	const combo = $derived(
		printer && nozzle !== null && filament
			? { printer, nozzle: String(nozzle), filament: filament.toLowerCase(), brick }
			: null
	);
	let profiles = $state<Derived[]>([]);
	let baseline = $state<Values>({});
	let validation = $state<Validation | null>(null);
	let open = $state(false);
	let saving = $state(false);
	let saveName = $state('');
	let saveDesc = $state('');
	let pin = $state(false);
	let includeBrick = $state(false);

	const count = $derived(Object.keys(overrides).length);
	const compatible = $derived(
		profiles.filter((d) => {
			const c = d.effective_combo;
			return (
				!c ||
				((!c.printer || c.printer === combo?.printer) &&
					(!c.nozzle || c.nozzle === combo?.nozzle) &&
					(!c.filament || c.filament === combo?.filament))
			);
		})
	);
	const options = $derived([
		{ value: '', label: 'Base profile (no derived profile)' },
		...compatible.map((d) => ({
			value: d.id,
			label: d.name,
			description: d.description || undefined
		}))
	]);

	async function loadProfiles() {
		try {
			profiles = await derivedApi.list();
		} catch {
			profiles = [];
		}
	}
	$effect(() => {
		loadProfiles();
	});

	// A pinned/removed profile that no longer fits the selection is dropped.
	$effect(() => {
		if (derivedId && profiles.length && !compatible.some((d) => d.id === derivedId))
			derivedId = null;
	});

	$effect(() => {
		const c = combo;
		const d = derivedId;
		if (!c) return;
		let live = true;
		settingsApi
			.baseline(c, d)
			.then((b) => live && (baseline = b))
			.catch(() => live && (baseline = {}));
		return () => (live = false);
	});

	// Debounced server-side validation (catalog + validate.py rules) of the effective overrides.
	$effect(() => {
		const c = combo;
		const ov = $state.snapshot(overrides) as Values;
		const d = derivedId;
		if (!c || (!Object.keys(ov).length && !d)) {
			validation = null;
			return;
		}
		const t = setTimeout(() => {
			settingsApi
				.validate(c, ov, d)
				.then((v) => (validation = v))
				.catch((e) => (validation = { ok: false, errors: [e.message], warnings: [] }));
		}, 300);
		return () => clearTimeout(t);
	});

	function startSave() {
		saveName = '';
		saveDesc = '';
		pin = false;
		includeBrick = brick;
		saving = true;
	}
	async function save() {
		if (!combo || !saveName.trim()) return;
		try {
			const d = await derivedApi.create({
				name: saveName.trim(),
				description: saveDesc,
				...(pin ? { printer: combo.printer, nozzle: combo.nozzle, filament: combo.filament } : {}),
				brick_layers: includeBrick,
				parent: derivedId,
				overrides: $state.snapshot(overrides) as Values
			});
			toasts.success(`Saved derived profile "${d.name}"`);
			saving = false;
			await loadProfiles();
			overrides = {};
			derivedId = d.id;
		} catch (e) {
			toasts.danger(e instanceof ApiError ? e.errors.join('; ') : String(e));
		}
	}
</script>

<div class="block">
	<div class="pick">
		<Select
			label="Derived profile"
			{options}
			value={derivedId ?? ''}
			onchange={(v) => (derivedId = v ? String(v) : null)}
		/>
		<a class="manage" href="/profiles/process">Manage</a>
	</div>
	<div class="row">
		<Button variant="tonal" onclick={() => (open = true)} disabled={!combo}>Custom settings</Button>
		{#if count}<Badge intent="primary">{count} modified</Badge>{/if}
		<Button
			variant="tonal"
			onclick={startSave}
			disabled={!count || !combo}
			disabledReason="Change a setting first"
		>
			Save as new profile
		</Button>
	</div>
	{#if validation && !validation.ok}
		<div role="alert" class="err">
			{#each validation.errors as e (e)}<p>{e}</p>{/each}
		</div>
	{:else if validation?.warnings.length}
		<div class="warn">
			{#each validation.warnings as w (w)}<p>{w}</p>{/each}
		</div>
	{/if}
</div>

<Dialog bind:open title="Custom settings (this job only)" size="xl">
	<SettingsPanel
		bind:values={overrides}
		{baseline}
		mode="overrides"
		errors={validation?.ok === false ? validation.errors : []}
	/>
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (overrides = {})} disabled={!count}>Reset all</Button>
		<Button variant={onslice ? 'tonal' : undefined} onclick={() => (open = false)}>Done</Button>
		{#if onslice}
			<Button
				intent="primary"
				disabled={validation?.ok === false}
				disabledReason="Fix the settings marked in red first"
				onclick={() => {
					open = false;
					onslice();
				}}
			>
				Slice
			</Button>
		{/if}
	{/snippet}
</Dialog>

<Dialog bind:open={saving} title="Save as new derived profile" size="sm">
	<div class="form">
		<Input label="Name" bind:value={saveName} placeholder="Tree support" />
		<Input label="Description" bind:value={saveDesc} />
		<Checkbox
			label={`Only for ${combo?.printer} / ${combo?.nozzle} mm / ${combo?.filament}`}
			bind:checked={pin}
		/>
		<Checkbox label="Brick layers" bind:checked={includeBrick} />
		<p class="note">
			{count} setting(s){derivedId ? ` on top of "${derivedId}"` : ''} are stored as the profile's delta.
		</p>
	</div>
	{#snippet footer()}
		<Button variant="tonal" onclick={() => (saving = false)}>Cancel</Button>
		<Button onclick={save} disabled={!saveName.trim()}>Save</Button>
	{/snippet}
</Dialog>

<style>
	.block,
	.form {
		display: grid;
		gap: 0.6rem;
	}
	.pick {
		display: flex;
		gap: 0.6rem;
		align-items: end;
	}
	.pick :global(.tr-field) {
		flex: 1;
	}
	.manage {
		padding-bottom: 0.6rem;
		font-size: 0.85rem;
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		align-items: center;
	}
	p {
		margin: 0.1rem 0;
		font-size: 0.82rem;
	}
	.err {
		color: #c62828;
	}
	.warn {
		color: #b26a00;
	}
	.note {
		opacity: 0.7;
	}
</style>
