<script lang="ts">
	import { onMount } from 'svelte';

	/** One uckprint camera, relayed by the api: always moving. The MJPEG stream (2 fps; the api caps it) plays while
	 * the tab is visible and stops while it is hidden. If the stream fails, a fresh snapshot every 3 s stands in and
	 * the stream is retried every 15 s. */
	let { id, label }: { id: string; label: string } = $props();

	const SNAPSHOT_MS = 3000;
	const RETRY_MS = 15000;
	let visible = $state(true);
	let live = $state(true); // false while falling back to snapshots
	let tick = $state(Date.now());
	let failed = $state(false);
	let frameTime = $state<string | null>(null);
	let failedAt = 0;

	const src = $derived(
		!visible
			? ''
			: live
				? `/api/cameras/${id}/stream?fps=2&t=${tick}`
				: `/api/cameras/${id}/snapshot?t=${tick}`
	);

	onMount(() => {
		const onVis = () => {
			visible = document.visibilityState === 'visible';
			if (visible) {
				live = true;
				tick = Date.now();
			}
		};
		onVis();
		document.addEventListener('visibilitychange', onVis);
		const timer = setInterval(() => {
			if (!visible) return;
			if (!live) {
				// snapshots while the stream is down; try the stream again now and then
				if (Date.now() - failedAt > RETRY_MS) live = true;
				tick = Date.now();
			} else if (failed) tick = Date.now();
		}, SNAPSHOT_MS);
		return () => {
			clearInterval(timer);
			document.removeEventListener('visibilitychange', onVis);
		};
	});
</script>

<figure class="camera" data-testid={`camera-${id}`}>
	{#if failed}
		<p class="off">Camera unavailable. Retrying…</p>
	{/if}
	{#if src}
		<img
			{src}
			alt={`${label} camera`}
			class={{ hidden: failed }}
			onload={() => {
				failed = false;
				frameTime = new Date().toLocaleTimeString();
			}}
			onerror={() => {
				if (live) {
					live = false;
					failedAt = Date.now();
				} else failed = true;
				tick = Date.now();
			}}
		/>
	{/if}
	<figcaption>
		<span class="muted">
			{live ? 'Live' : frameTime ? `Snapshot ${frameTime} (live view reconnecting)` : 'Loading…'}
		</span>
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
