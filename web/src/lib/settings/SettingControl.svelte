<script lang="ts">
	import { Badge, Button, Input, Select, Switch, Textarea } from '@ruckc/truss-ui';
	import {
		boolValue,
		checkText,
		fromText,
		isTrue,
		toText,
		type CatalogEntry,
		type Raw
	} from './catalog';

	let {
		entry,
		value,
		baseline,
		modified,
		onchange,
		onreset
	}: {
		entry: CatalogEntry;
		value: Raw | undefined; // current value (the explicit one, else the baseline)
		baseline: Raw | undefined;
		modified: boolean;
		onchange: (v: Raw) => void;
		onreset: () => void;
	} = $props();

	const text = $derived(toText(entry, value));
	const error = $derived(checkText(entry, text));
	const name = $derived(entry.label + (entry.unit ? ` (${entry.unit})` : ''));
	const hint = $derived(
		baseline === undefined ? '' : `Default: ${toText(entry, baseline) || '(empty)'}`
	);
	const options = $derived(entry.enum?.map((o) => ({ value: o.value, label: o.label })) ?? []);
	const selected = $derived(options.some((o) => o.value === text) ? text : null);
</script>

<div class={['row', modified && 'modified']} data-key={entry.key} title={entry.tooltip}>
	<div class="name">
		<span class="label">{entry.label}</span>
		{#if modified}<span class="dot" role="img" aria-label="modified"></span>{/if}
		{#if entry.level !== 'basic'}<Badge>{entry.level}</Badge>{/if}
		<code>{entry.key}</code>
	</div>
	<div class="ctl">
		{#if entry.type === 'bool'}
			<Switch
				aria-label={name}
				checked={isTrue(value)}
				onchange={(on) => onchange(boolValue(entry, on))}
			/>
		{:else if entry.type === 'enum' && !entry.editable}
			<Select
				ariaLabel={name}
				{options}
				value={selected}
				searchable={options.length > 8}
				onchange={(v) => onchange(fromText(entry, String(v), value))}
			/>
		{:else if entry.multiline}
			<Textarea
				aria-label={name}
				mono
				rows={3}
				value={text}
				oninput={(e) => onchange(fromText(entry, e.currentTarget.value, value))}
			/>
		{:else}
			<Input
				aria-label={name}
				value={text}
				placeholder={entry.default !== undefined ? String(entry.default) : undefined}
				error={error ?? undefined}
				inputmode={entry.type === 'int' || entry.type === 'float' || entry.type === 'percent'
					? 'decimal'
					: undefined}
				oninput={(e) => onchange(fromText(entry, e.currentTarget.value, value))}
			/>
		{/if}
		{#if entry.unit}<span class="unit">{entry.unit}</span>{/if}
		<Button
			variant="minimal"
			size="sm"
			aria-label={`Reset ${entry.label}`}
			disabled={!modified}
			disabledReason="Not modified"
			onclick={onreset}
		>
			Reset
		</Button>
	</div>
	{#if entry.tooltip}<p class="tip">{entry.tooltip}</p>{/if}
	{#if modified && hint}<p class="def">{hint}</p>{/if}
</div>

<style>
	.row {
		display: grid;
		grid-template-columns: minmax(10rem, 1fr) minmax(12rem, 1.2fr);
		column-gap: 1rem;
		align-items: center;
		padding: 0.45rem 0.6rem;
		border-left: 3px solid transparent;
		border-bottom: 1px solid color-mix(in srgb, currentColor 8%, transparent);
	}
	.row.modified {
		border-left-color: var(--tr-color-primary, #3b82f6);
		background: color-mix(in srgb, var(--tr-color-primary, #3b82f6) 7%, transparent);
	}
	.name {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem;
		align-items: baseline;
	}
	.label {
		font-weight: 500;
	}
	code {
		font-size: 0.7rem;
		opacity: 0.55;
		overflow-wrap: anywhere;
	}
	.dot {
		width: 0.5rem;
		height: 0.5rem;
		border-radius: 50%;
		background: var(--tr-color-primary, #3b82f6);
		align-self: center;
	}
	.ctl {
		display: flex;
		gap: 0.4rem;
		align-items: center;
	}
	.ctl :global(.tr-field) {
		flex: 1;
	}
	.unit {
		font-size: 0.8rem;
		opacity: 0.7;
		white-space: nowrap;
	}
	.tip,
	.def {
		grid-column: 1 / -1;
		margin: 0.2rem 0 0;
		font-size: 0.78rem;
		opacity: 0.65;
	}
	.def {
		opacity: 0.8;
	}
	@container (max-width: 34rem) {
		.row {
			grid-template-columns: 1fr;
			row-gap: 0.3rem;
		}
	}
</style>
