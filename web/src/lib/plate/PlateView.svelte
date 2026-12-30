<script lang="ts">
	import { fillHeight } from '../fillHeight';
	import { Button, NumberInput, Spinner } from '@ruckc/truss-ui';
	import { PlateScene, identity, loadGeometry, type Bed, type Transform } from './scene';

	/** `lockTilt`: only move and turn about Z (calibration benchmarks: their sections are by height, and scaling would
	 * change what they measure); a new file keeps the turn and the position (the benchmark regenerated for new
	 * parameters). `fixed`: a view only, at the bed's center with no controls (model previews, the first layer). */
	let {
		file,
		bed,
		lockTilt = false,
		fixed = false,
		asPlaced = false,
		loading = false
	}: {
		file: File | null;
		bed: Bed | null;
		lockTilt?: boolean;
		fixed?: boolean;
		/** the file is already in bed coordinates (a placed job): show it where it is */
		asPlaced?: boolean;
		/** the page is still fetching the file: cover the view with a spinner */
		loading?: boolean;
	} = $props();

	let host: HTMLDivElement;
	let plate: PlateScene | null = null;
	let t = $state<Transform>(identity());
	let uniform = $state(true);
	let loaded = $state(false);
	let error = $state<string | null>(null);
	let size = $state({ x: 0, y: 0, z: 0 });
	let outOfBounds = $state(false);

	const EPS = 0.01;
	const axes = ['x', 'y', 'z'] as const;

	function refresh() {
		if (!plate || !loaded) return;
		const b = plate.bounds(t);
		if (!b) return;
		size = { x: b.max.x - b.min.x, y: b.max.y - b.min.y, z: b.max.z - b.min.z };
		const v = plate.bed;
		outOfBounds =
			b.min.x < -EPS ||
			b.min.y < -EPS ||
			b.min.z < -EPS ||
			b.max.x > v.x + EPS ||
			b.max.y > v.y + EPS ||
			b.max.z > v.z + EPS;
		plate.setTransform(t);
		plate.setOutOfBounds(outOfBounds);
	}

	/** Move so the lowest point rests on the bed. */
	export function dropToBed() {
		const b = plate?.bounds(t);
		if (b) t.pos.z -= b.min.z;
	}
	/** Centre the footprint on the bed. */
	export function center() {
		const b = plate?.bounds(t);
		if (!b || !plate) return;
		t.pos.x += plate.bed.x / 2 - (b.min.x + b.max.x) / 2;
		t.pos.y += plate.bed.y / 2 - (b.min.y + b.max.y) / 2;
	}
	function reset() {
		t = identity();
		dropToBed();
		center();
	}
	function fit() {
		const b = plate?.bounds({ ...t, scale: { x: 1, y: 1, z: 1 } });
		if (!b || !plate) return;
		const s = Math.min(
			plate.bed.x / (b.max.x - b.min.x),
			plate.bed.y / (b.max.y - b.min.y),
			plate.bed.z / (b.max.z - b.min.z)
		);
		t.scale = { x: s, y: s, z: s };
		dropToBed();
		center();
	}
	function setScale(axis: (typeof axes)[number], v: number | null) {
		if (v === null || v <= 0) return;
		if (uniform) t.scale = { x: v, y: v, z: v };
		else t.scale[axis] = v;
	}

	/** Where the model sits: its footprint's center on the bed (mm) and its turn about Z (degrees). */
	export function placement(): { x: number; y: number; rot_z: number } | null {
		const b = plate?.bounds(t);
		if (!b || !loaded || !plate) return null;
		return { x: (b.min.x + b.max.x) / 2, y: (b.min.y + b.max.y) / 2, rot_z: t.rot.z };
	}

	/** The model file to upload: STL baked from the transformed geometry, or the original if no plate. */
	export async function exportFile(): Promise<File | null> {
		if (!plate || !loaded || !file) return file;
		const name = file.name.replace(/\.[^.]+$/, '') + '.stl';
		return new File([plate.exportSTL(t)], name, { type: 'model/stl' });
	}

	$effect(() => {
		try {
			plate = new PlateScene(host);
		} catch (e) {
			error = `3D view unavailable (WebGL): ${e instanceof Error ? e.message : String(e)}`;
			return;
		}
		return () => {
			plate?.dispose();
			plate = null;
		};
	});

	$effect(() => {
		if (bed && plate) {
			plate.setBed(bed);
			if (loaded) {
				if (!asPlaced) center();
				refresh();
				const b = plate.bounds(t);
				if (b) plate.frameOn(b);
			} else refresh();
		}
	});

	$effect(() => {
		const f = file;
		loaded = false;
		if (plate) error = null;
		if (!f || !plate) {
			plate?.setGeometry(null);
			return;
		}
		let stale = false;
		loadGeometry(f)
			.then((geo) => {
				if (stale || !plate) return;
				const keep = lockTilt && !fixed && loaded ? placement() : null;
				plate.setGeometry(geo);
				t = identity();
				loaded = true;
				if (keep) t.rot.z = keep.rot_z;
				if (!asPlaced) {
					dropToBed();
					center();
				}
				if (keep) {
					t.pos.x += keep.x - plate.bed.x / 2;
					t.pos.y += keep.y - plate.bed.y / 2;
				}
				// zoom to the model, as the G-code preview does (small parts are specks in a whole build volume)
				const b = plate.bounds(t);
				if (b) plate.frameOn(b);
			})
			.catch((e) => {
				if (!stale) error = e instanceof Error ? e.message : String(e);
			});
		return () => (stale = true);
	});

	// Re-render whenever the transform changes.
	$effect(() => {
		void [t.pos.x, t.pos.y, t.pos.z, t.rot.x, t.rot.y, t.rot.z, t.scale.x, t.scale.y, t.scale.z];
		refresh();
	});

	const fmt = (n: number) => n.toFixed(1);
</script>

<section class="plate" aria-label="Build plate">
	<div class="stage">
		<div class="view" bind:this={host} {@attach fillHeight()} data-testid="plate-canvas"></div>
		{#if !error && (loading || (file && !loaded))}
			<div class="busy">
				<Spinner size={48} label="Loading the model" />
			</div>
		{/if}
	</div>
	<div class="side">
		{#if bed}
			<p class="meta">Build volume {bed.x} x {bed.y} x {bed.z} mm</p>
		{/if}
		{#if error}
			<p class="warn" role="alert">Could not preview model: {error}</p>
		{:else if !file && !loading}
			<p class="meta">Choose a model to preview it on the plate.</p>
		{:else if loaded}
			<p class="meta">Size {fmt(size.x)} x {fmt(size.y)} x {fmt(size.z)} mm</p>
			{#if outOfBounds}
				<p class="warn" role="alert">Model exceeds the build volume.</p>
			{/if}

			{#if fixed}
				<!-- view only -->
			{:else}
				<fieldset>
					<legend>Move (mm)</legend>
					<div class="triple">
						{#each axes as a (a)}
							<NumberInput
								label={a.toUpperCase()}
								step={1}
								value={Math.round(t.pos[a] * 100) / 100}
								onchange={(v) => v !== null && (t.pos[a] = v)}
							/>
						{/each}
					</div>
					<div class="row">
						<Button size="sm" variant="tonal" onclick={center}>Center</Button>
						<Button size="sm" variant="tonal" onclick={dropToBed}>Drop to bed</Button>
					</div>
				</fieldset>

				<fieldset>
					<legend>{lockTilt ? 'Turn (deg)' : 'Rotate (deg)'}</legend>
					<div class="triple">
						{#each lockTilt ? (['z'] as const) : axes as a (a)}
							<NumberInput
								label={a.toUpperCase()}
								step={15}
								value={t.rot[a]}
								onchange={(v) => v !== null && ((t.rot[a] = v), dropToBed(), center())}
							/>
						{/each}
					</div>
				</fieldset>

				{#if lockTilt}
					<div class="row">
						<Button size="sm" variant="tonal" onclick={reset}>Reset</Button>
					</div>
				{:else}
					<fieldset>
						<legend>Scale</legend>
						<label class="chk"><input type="checkbox" bind:checked={uniform} /> Uniform</label>
						<div class="triple">
							{#each axes as a (a)}
								<NumberInput
									label={a.toUpperCase()}
									step={0.1}
									min={0.01}
									value={Math.round(t.scale[a] * 1000) / 1000}
									onchange={(v) => setScale(a, v)}
								/>
							{/each}
						</div>
						<div class="row">
							<Button size="sm" variant="tonal" onclick={fit}>Fit to bed</Button>
							<Button size="sm" variant="tonal" onclick={reset}>Reset</Button>
						</div>
					</fieldset>
				{/if}
			{/if}
		{/if}
	</div>
</section>

<style>
	.plate {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 25rem;
		gap: 1rem;
	}
	.stage {
		position: relative;
		min-width: 0;
	}
	.busy {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		border-radius: 0.5rem;
		background: rgb(0 0 0 / 0.35);
		pointer-events: none;
	}
	.view {
		height: 28rem;
		min-width: 0;
		border-radius: 0.5rem;
		overflow: hidden;
		border: 1px solid #3d4554;
	}
	.view :global(canvas) {
		display: block;
	}
	.side {
		display: grid;
		gap: 0.75rem;
		align-content: start;
	}
	.meta {
		margin: 0;
		opacity: 0.75;
		font-size: 0.85rem;
	}
	.warn {
		margin: 0;
		padding: 0.5rem 0.75rem;
		border-radius: 0.375rem;
		background: #5c1a1d;
		color: #ffd9db;
		font-size: 0.9rem;
	}
	fieldset {
		display: grid;
		gap: 0.5rem;
		border: 1px solid #3d4554;
		border-radius: 0.375rem;
		margin: 0;
		padding: 0.5rem 0.75rem 0.75rem;
	}
	.triple {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 0.5rem;
	}
	.row {
		display: flex;
		gap: 0.5rem;
		flex-wrap: wrap;
	}
	.chk {
		font-size: 0.85rem;
	}
	@media (max-width: 800px) {
		.plate {
			grid-template-columns: 1fr;
		}
	}
</style>
