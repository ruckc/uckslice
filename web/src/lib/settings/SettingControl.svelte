<script lang="ts">
	import { Button, Input, Select, Switch, Textarea } from '@ruckc/truss-ui';
	import {
		boolValue,
		checkText,
		fromText,
		isTrue,
		toText,
		type CatalogEntry,
		type Raw
	} from './catalog';

	/** One setting, laid out as in OrcaSlicer: the label on one line (its description on hover), the control with its
	 * unit, and a reset button once it differs from the default. */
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
	const defaultText = $derived(baseline === undefined ? '' : toText(entry, baseline) || '(empty)');
	const help = $derived(
		[entry.label, entry.tooltip, modified && defaultText ? `Default: ${defaultText}` : '']
			.filter(Boolean)
			.join('\n\n')
	);
	const options = $derived(entry.enum?.map((o) => ({ value: o.value, label: o.label })) ?? []);
	const selected = $derived(options.some((o) => o.value === text) ? text : null);
	const wide = $derived(entry.multiline);
</script>

<div class={['row', { modified, wide }]} data-key={entry.key}>
	<span class="label" title={help}>
		{#if modified}<span class="dot" aria-hidden="true"></span>{/if}
		{entry.label}
	</span>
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
				rows={4}
				value={text}
				oninput={(e) => onchange(fromText(entry, e.currentTarget.value, value))}
			/>
		{:else}
			<Input
				aria-label={name}
				size="sm"
				value={text}
				placeholder={entry.default !== undefined ? String(entry.default) : undefined}
				error={error ?? undefined}
				inputmode={entry.type === 'int' || entry.type === 'float' || entry.type === 'percent'
					? 'decimal'
					: undefined}
				oninput={(e) => onchange(fromText(entry, e.currentTarget.value, value))}
			/>
		{/if}
		<span class="unit">{entry.unit ?? ''}</span>
		<span class="reset">
			{#if modified}
				<Button
					variant="minimal"
					size="sm"
					aria-label={`Reset ${entry.label} to ${defaultText || 'its default'}`}
					title={`Reset to ${defaultText || 'the default'}`}
					onclick={onreset}
				>
					↺
				</Button>
			{/if}
		</span>
	</div>
</div>

<style>
	.row {
		display: grid;
		grid-template-columns: minmax(0, 17rem) minmax(0, 1fr);
		column-gap: 1rem;
		align-items: center;
		padding: 0.25rem 0.5rem;
		min-height: 2.25rem;
	}
	.row:hover {
		background: color-mix(in srgb, currentColor 4%, transparent);
	}
	.row.wide {
		grid-template-columns: 1fr;
		row-gap: 0.25rem;
	}
	.label {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		cursor: help;
	}
	.modified .label {
		color: var(--tr-primary, #1d5fd1);
		font-weight: 500;
	}
	.dot {
		flex: none;
		width: 0.45rem;
		height: 0.45rem;
		border-radius: 50%;
		background: var(--tr-primary, #1d5fd1);
	}
	.ctl {
		display: grid;
		grid-template-columns: minmax(0, 16rem) 3.5rem 2rem;
		gap: 0.25rem;
		align-items: center;
	}
	.wide .ctl {
		grid-template-columns: minmax(0, 1fr) 0 2rem;
	}
	.unit {
		font-size: 0.8rem;
		opacity: 0.7;
		white-space: nowrap;
	}
	@container (max-width: 30rem) {
		.row {
			grid-template-columns: 1fr;
			row-gap: 0.2rem;
		}
	}
</style>
