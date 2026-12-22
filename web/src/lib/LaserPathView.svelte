<script lang="ts">
	import type { Segment } from './laser';

	/** Top-down laser toolpath: the work area around the origin (a cross), burns shaded by power. Coordinates are mm
	 * from the work origin, Y up. */
	let {
		segments,
		area = null,
		height = 420
	}: { segments: Segment[]; area?: [number, number] | null; height?: number } = $props();

	let canvas: HTMLCanvasElement;
	let width = $state(600);

	const box = $derived.by(() => {
		let x0 = Infinity,
			y0 = Infinity,
			x1 = -Infinity,
			y1 = -Infinity;
		for (const [a, b, c, d] of segments) {
			x0 = Math.min(x0, a, c);
			y0 = Math.min(y0, b, d);
			x1 = Math.max(x1, a, c);
			y1 = Math.max(y1, b, d);
		}
		if (!segments.length) [x0, y0, x1, y1] = [-10, -10, 10, 10];
		// always show the origin, with a margin
		x0 = Math.min(x0, 0);
		y0 = Math.min(y0, 0);
		x1 = Math.max(x1, 0);
		y1 = Math.max(y1, 0);
		const m = Math.max(x1 - x0, y1 - y0) * 0.08 + 2;
		return { x0: x0 - m, y0: y0 - m, x1: x1 + m, y1: y1 + m };
	});

	$effect(() => {
		const ctx = canvas?.getContext('2d');
		if (!ctx) return;
		const dpr = window.devicePixelRatio || 1;
		canvas.width = width * dpr;
		canvas.height = height * dpr;
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		const { x0, y0, x1, y1 } = box;
		const k = Math.min(width / (x1 - x0), height / (y1 - y0));
		const ox = (width - (x1 - x0) * k) / 2 - x0 * k;
		const oy = (height - (y1 - y0) * k) / 2 + y1 * k;
		const X = (x: number) => ox + x * k;
		const Y = (y: number) => oy - y * k;
		ctx.fillStyle = '#1b1f27';
		ctx.fillRect(0, 0, width, height);
		// the origin
		ctx.strokeStyle = '#5b8def';
		ctx.lineWidth = 1;
		ctx.beginPath();
		ctx.moveTo(X(0) - 12, Y(0));
		ctx.lineTo(X(0) + 12, Y(0));
		ctx.moveTo(X(0), Y(0) - 12);
		ctx.lineTo(X(0), Y(0) + 12);
		ctx.stroke();
		ctx.lineWidth = Math.max(1, k * 0.15);
		ctx.lineCap = 'round';
		for (const [a, b, c, d, p] of segments) {
			ctx.strokeStyle = `rgba(255, 170, 60, ${0.15 + 0.85 * p})`;
			ctx.beginPath();
			ctx.moveTo(X(a), Y(b));
			ctx.lineTo(X(c), Y(d));
			ctx.stroke();
		}
	});
</script>

<div class="wrap" bind:clientWidth={width} style:height={`${height}px`}>
	<canvas
		bind:this={canvas}
		style:width={`${width}px`}
		style:height={`${height}px`}
		data-testid="laser-path"
	></canvas>
	{#if area}
		<span class="note">Work area {area[0]} × {area[1]} mm · the cross is the work origin</span>
	{/if}
</div>

<style>
	.wrap {
		position: relative;
		border-radius: 0.5rem;
		overflow: hidden;
		border: 1px solid #3d4554;
	}
	canvas {
		display: block;
	}
	.note {
		position: absolute;
		left: 0.5rem;
		bottom: 0.4rem;
		font-size: 0.8rem;
		color: #c8cfdb;
	}
</style>
