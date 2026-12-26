<script lang="ts">
	import {
		Badge,
		Button,
		Input,
		Page,
		Panel,
		Select,
		Switch,
		Tag,
		Textarea,
		toasts
	} from '@ruckc/truss-ui';
	import { profileApi, type Composed, type Fragment } from '../../lib/profileApi';
	import SettingsPanel from '../../lib/settings/SettingsPanel.svelte';
	import type { Scope, Values } from '../../lib/settings/catalog';

	const PRINTERS = ['ender5', 'a350'];
	const NOZZLES = ['0.2', '0.4', '0.6', '0.8'];
	const FILAMENTS = ['pla', 'petg', 'abs', 'asa'];

	let printer = $state<string | null>('ender5');
	let nozzle = $state<string | null>('0.4');
	let filament = $state<string | null>('pla');
	let brick = $state(false);

	let fragments = $state<Fragment[]>([]);
	let selected = $state<string | null>(null);
	let original = $state<Record<string, unknown>>({});
	let defaults = $state<Record<string, unknown>>({});
	let modified = $state(false);
	let draft = $state<Record<string, unknown>>({});
	let rawMode = $state(false);
	let panelMode = $state(false);
	let rawText = $state('');
	let rawError = $state('');
	let newKey = $state('');
	let saveErrors = $state<string[]>([]);
	let composed = $state<Composed | null>(null);
	let busy = $state(false);

	const dirty = $derived(JSON.stringify(draft) !== JSON.stringify(original));

	// Fragments that apply to the current selection, in layer order.
	const layerIds = $derived.by(() => {
		const have = new Set(fragments.map((f) => f.id));
		const ids = [
			'base/machine',
			'base/process',
			'base/filament',
			`printers/${printer}/machine`,
			`printers/${printer}/process`,
			`nozzles/${nozzle}/machine`,
			`nozzles/${nozzle}/process`,
			`filaments/${filament}`,
			`printers/${printer}/filaments/${filament}`,
			...(brick ? ['overlays/brick_layers'] : [])
		];
		return ids.filter((i) => have.has(i));
	});
	const layerOptions = $derived(
		layerIds.map((id) => ({
			value: id,
			label: id + (fragments.find((f) => f.id === id)?.modified ? ' (modified)' : '')
		}))
	);

	async function loadFragments() {
		fragments = await profileApi.fragments();
	}
	$effect(() => {
		loadFragments();
	});

	// Keep the selected layer valid when the printer/nozzle/filament choice changes.
	$effect(() => {
		if (layerIds.length && (!selected || !layerIds.includes(selected))) {
			selected =
				layerIds.find((i) => i.startsWith('nozzles/') && i.endsWith('/process')) ?? layerIds[0];
		}
	});

	async function open(id: string) {
		const doc = await profileApi.fragment(id);
		original = doc.content;
		defaults = doc.default;
		modified = doc.modified;
		draft = structuredClone($state.snapshot(doc.content));
		rawText = JSON.stringify(draft, null, 2);
		rawError = '';
		saveErrors = [];
	}
	$effect(() => {
		if (selected) open(selected);
	});

	// Live composed preview + validation (debounced), overlaying the unsaved draft.
	$effect(() => {
		const combo = { printer: printer ?? '', nozzle: nozzle ?? '', filament: filament ?? '', brick };
		const id = selected;
		const content = $state.snapshot(draft) as Record<string, unknown>;
		if (!combo.printer || !combo.nozzle || !combo.filament) return;
		const t = setTimeout(async () => {
			composed = await profileApi
				.validate(combo, id ? { id, content } : undefined)
				.catch((e) => ({ ok: false, errors: [String(e.message)], warnings: [] }));
		}, 250);
		return () => clearTimeout(t);
	});

	const fragScope = $derived(
		(['machine', 'process', 'filament'] as Scope[]).find((s) => s === draft.type) ?? 'process'
	);
	const fmt = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v));
	function setValue(key: string, text: string) {
		const prev = draft[key];
		if (typeof prev === 'string') draft[key] = text;
		else {
			try {
				draft[key] = JSON.parse(text);
			} catch {
				draft[key] = text;
			}
		}
		rawText = JSON.stringify(draft, null, 2);
	}
	function removeKey(key: string) {
		delete draft[key];
		rawText = JSON.stringify(draft, null, 2);
	}
	function addKey() {
		const k = newKey.trim();
		if (k && !(k in draft)) draft[k] = '';
		newKey = '';
		rawText = JSON.stringify(draft, null, 2);
	}
	function onRaw(text: string) {
		rawText = text;
		try {
			const v = JSON.parse(text);
			if (v === null || typeof v !== 'object' || Array.isArray(v))
				throw new Error('must be a JSON object');
			draft = v;
			rawError = '';
		} catch (e) {
			rawError = (e as Error).message;
		}
	}

	async function save() {
		if (!selected || rawError) return;
		busy = true;
		const r = await profileApi.save(selected, $state.snapshot(draft) as Record<string, unknown>);
		busy = false;
		if (r.ok) {
			saveErrors = [];
			toasts.success(`Saved ${selected}`);
			await loadFragments();
			await open(selected);
		} else saveErrors = r.errors;
	}
	async function revert() {
		if (!selected) return;
		busy = true;
		await profileApi.revert(selected);
		busy = false;
		toasts.success(`Reverted ${selected} to default`);
		await loadFragments();
		await open(selected);
	}

	const status = $derived(composed?.status ?? {});
	const flagged = $derived(
		Object.entries(status).filter(([, s]) => s && s !== 'verified') as [string, string][]
	);
	const keys = $derived(Object.keys(draft));
	const preview = $derived(
		composed
			? JSON.stringify(
					{ machine: composed.machine, process: composed.process, filament: composed.filament },
					null,
					2
				)
			: ''
	);
</script>

<Page title="Profiles" subtitle="Edit layered profile fragments and preview the composed result">
	<div class="selectors">
		<Select
			label="Printer"
			options={PRINTERS.map((v) => ({ value: v, label: v }))}
			bind:value={printer}
		/>
		<Select
			label="Nozzle"
			options={NOZZLES.map((v) => ({ value: v, label: `${v} mm` }))}
			bind:value={nozzle}
		/>
		<Select
			label="Filament"
			options={FILAMENTS.map((v) => ({ value: v, label: v.toUpperCase() }))}
			bind:value={filament}
		/>
		<Switch label="Brick layers" bind:checked={brick} />
	</div>

	<div class="panes">
		<Panel title="Fragment" subtitle="Later layers win">
			<div class="stack">
				<Select label="Layer" options={layerOptions} bind:value={selected} />
				<div class="row">
					{#if modified}<Tag intent="warning">modified from default</Tag>{:else}<Tag>
							default
						</Tag>{/if}
					{#if dirty}<Tag intent="primary">unsaved</Tag>{/if}
					<Switch
						label="Settings panel"
						bind:checked={panelMode}
						onchange={(on) => on && (rawMode = false)}
					/>
					<Switch
						label="Raw JSON"
						bind:checked={rawMode}
						onchange={(on) => {
							if (on) {
								panelMode = false;
								rawText = JSON.stringify(draft, null, 2);
							}
						}}
					/>
					<a href="/profiles/derived">Derived profiles</a>
				</div>

				{#if panelMode}
					<SettingsPanel
						bind:values={draft as Values}
						baseline={defaults as Values}
						mode="document"
						scope={fragScope}
						maxHeight="28rem"
					/>
				{:else if rawMode}
					<Textarea
						label="Fragment JSON"
						rows={16}
						value={rawText}
						oninput={(e) => onRaw(e.currentTarget.value)}
						spellcheck={false}
					/>
					{#if rawError}<p class="err">{rawError}</p>{/if}
				{:else}
					<div class="kv" role="group" aria-label="Fragment values">
						{#each keys as key (key)}
							<div class="kvrow">
								<code class={key.startsWith('_') ? 'meta' : ''}>{key}</code>
								<Input
									aria-label={`Value of ${key}`}
									mono
									value={fmt(draft[key])}
									oninput={(e) => setValue(key, e.currentTarget.value)}
								/>
								<Button variant="tonal" size="sm" onclick={() => removeKey(key)}>Remove</Button>
							</div>
						{/each}
					</div>
					<div class="row">
						<Input aria-label="New key" placeholder="new_key" mono bind:value={newKey} />
						<Button variant="tonal" onclick={addKey} disabled={!newKey.trim()}>Add key</Button>
					</div>
				{/if}

				{#if saveErrors.length}
					<div class="msgs" role="alert">
						<strong>Not saved</strong>
						{#each saveErrors as e (e)}<p class="err">{e}</p>{/each}
					</div>
				{/if}

				<div class="row">
					<Button
						onclick={save}
						disabled={!dirty || busy || !!rawError}
						disabledReason={dirty ? 'Fix the JSON first' : 'No changes'}
					>
						Save
					</Button>
					<Button
						variant="tonal"
						onclick={revert}
						disabled={!modified || busy}
						disabledReason="Already at default"
					>
						Revert to default
					</Button>
					<Button
						variant="tonal"
						onclick={() => (draft = structuredClone($state.snapshot(original)))}
						disabled={!dirty}
					>
						Discard edits
					</Button>
				</div>
				{#if modified && JSON.stringify(defaults) !== JSON.stringify(original)}
					<p class="note">Baked-in default differs from your override.</p>
				{/if}
			</div>
		</Panel>

		<Panel title="Composed preview" subtitle="machine / process / filament as sent to the slicer">
			<div class="stack">
				<div class="row">
					{#if composed}
						<Badge intent={composed.ok ? 'success' : 'danger'}>
							{composed.ok ? 'valid' : `${composed.errors.length} error(s)`}
						</Badge>
						<Badge intent="warning">{composed.warnings.length} warning(s)</Badge>
					{/if}
					{#each flagged as [layer, s] (layer)}
						<Tag intent="warning">{layer}: {s}</Tag>
					{/each}
				</div>
				<div class="msgs" aria-label="Validation messages" aria-live="polite">
					{#each composed?.errors ?? [] as e (e)}<p class="err">{e}</p>{/each}
					{#each composed?.warnings ?? [] as w (w)}<p class="warn">{w}</p>{/each}
					{#if composed && !composed.errors.length && !composed.warnings.length}<p class="note">
							No messages.
						</p>{/if}
				</div>
				<pre class="preview" aria-label="Composed profile">{preview}</pre>
			</div>
		</Panel>
	</div>
</Page>

<style>
	.selectors {
		display: flex;
		flex-wrap: wrap;
		gap: 1rem;
		align-items: end;
		margin-bottom: 1rem;
	}
	.panes {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(26rem, 1fr));
		gap: 1rem;
		align-items: start;
	}
	.stack {
		display: grid;
		gap: 0.75rem;
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		align-items: center;
	}
	.kv {
		display: grid;
		gap: 0.4rem;
		max-height: 24rem;
		overflow: auto;
	}
	.kvrow {
		display: grid;
		grid-template-columns: 11rem 1fr auto;
		gap: 0.5rem;
		align-items: center;
	}
	code {
		overflow-wrap: anywhere;
		font-size: 0.8rem;
	}
	code.meta {
		opacity: 0.6;
	}
	.preview {
		margin: 0;
		max-height: 30rem;
		overflow: auto;
		font-size: 0.75rem;
		padding: 0.75rem;
		border: 1px solid color-mix(in srgb, currentColor 20%, transparent);
		border-radius: 0.5rem;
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
