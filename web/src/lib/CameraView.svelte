<script lang="ts">
	import { Button } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';

	/** One uckprint camera, relayed by the api: a snapshot every few seconds, or uckprint's MJPEG stream when "Live" is
	 * on (2 fps; the api caps it). Snapshots pause while the tab is hidden; the live view stops when switched off. */
	let { id, label }: { id: string; label: string } = $props();

	const SNAPSHOT_MS = 3000;
	let live = $state(false);
	let tick = $state(Date.now());
	let failed = $state(false);
	let frameTime = $state<string | null>(null);

	const src = $derived(
		live ? `/api/cameras/${id}/stream?fps=2&t=${tick}` : `/api/cameras/${id}/snapshot?t=${tick}`
	);

	onMount(() => {
		const timer = setInterval(() => {
			if (!live && document.visibilityState === 'visible') tick = Date.now();
		}, SNAPSHOT_MS);
		return () => clearInterval(timer);
	});

	function toggle() {
		live = !live;
		failed = false;
		tick = Date.now();
	}
</script>

<figure class="camera" data-testid={`camera-${id}`}>
	{#if failed}
		<p class="off">Camera unavailable. Retrying…</p>
	{/if}
	<img
		{src}
		alt={`${label} camera${live ? ' (live)' : ''}`}
		class={{ hidden: failed }}
		onload={() => {
			failed = false;
			frameTime = new Date().toLocaleTimeString();
		}}
		onerror={() => (failed = true)}
	/>
	<figcaption>
		<span class="muted">
			{live ? 'Live, 2 fps' : frameTime ? `Snapshot ${frameTime}` : 'Loading…'}
		</span>
		<Button size="sm" variant={live ? 'filled' : 'tonal'} aria-pressed={live} onclick={toggle}>
			{live ? 'Stop live' : 'Live'}
		</Button>
	</figcaption>
</figure>

<style>
	.camera {
		margin: 0;
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
	}
	img {
		width: 100%;
		aspect-ratio: 16 / 9;
		object-fit: contain;
		background: #000;
		border-radius: 6px;
	}
	img.hidden {
		display: none;
	}
	.off {
		aspect-ratio: 16 / 9;
		display: grid;
		place-items: center;
		margin: 0;
		background: #111;
		color: #ccc;
		border-radius: 6px;
	}
	figcaption {
		display: flex;
		justify-content: space-between;
		align-items: center;
	}
	.muted {
		opacity: 0.7;
		font-size: 0.85em;
	}
</style>
