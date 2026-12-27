<script lang="ts">
	import { Button, MenuButton, toasts } from '@ruckc/truss-ui';
	import type { MenuEntry } from '@ruckc/truss-ui';
	import { operatorApi, type LightState } from './operator.svelte';

	/** The camera light (uckprint `light` action): a toggle, with brightness and colour in its menu. Shown only when
	 * the printer's firmware reports a light. Works while printing. */
	let {
		printerId,
		light,
		onchange
	}: { printerId: string; light: LightState | null; onchange?: () => void } = $props();

	let busy = $state(false);
	const on = $derived(!!light?.on);

	async function set(next: { on: boolean; brightness?: number; color?: string }) {
		busy = true;
		try {
			await operatorApi.control(printerId, {
				action: 'light',
				on: next.on,
				brightness: next.brightness ?? light?.brightness ?? 1,
				color: next.color ?? light?.color ?? '#ffffff'
			});
			onchange?.();
		} catch (e) {
			toasts.danger(`Light: ${e instanceof Error ? e.message : e}`);
		} finally {
			busy = false;
		}
	}

	const items = $derived<MenuEntry[]>([
		...[1, 0.5, 0.25].map((b) => ({
			label: `Brightness ${b * 100}%`,
			icon: 'sun' as const,
			onselect: () => set({ on: true, brightness: b })
		})),
		{ divider: true },
		{ label: 'White', icon: 'sun' as const, onselect: () => set({ on: true, color: '#ffffff' }) },
		{
			label: 'Warm white',
			icon: 'sun' as const,
			onselect: () => set({ on: true, color: '#ffc58f' })
		}
	]);
</script>

<div class="light">
	<Button
		size="sm"
		variant={on ? 'filled' : 'tonal'}
		icon="sun"
		aria-label={on ? 'Turn the camera light off' : 'Turn the camera light on'}
		aria-pressed={on}
		disabled={busy}
		onclick={() => set({ on: !on })}
	/>
	<MenuButton
		size="sm"
		icon="more"
		iconOnly
		variant="minimal"
		align="end"
		label="Light settings"
		{items}
	/>
</div>

<style>
	.light {
		display: inline-flex;
		gap: 0.25rem;
	}
</style>
