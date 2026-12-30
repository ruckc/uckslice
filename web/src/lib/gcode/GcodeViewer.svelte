<script lang="ts">
	import { fillHeight } from '../fillHeight';
	import { Button, Checkbox, Slider } from '@ruckc/truss-ui';
	import {
		BufferAttribute,
		BufferGeometry,
		Color,
		Group,
		LineBasicMaterial,
		LineSegments,
		PerspectiveCamera,
		Scene,
		Vector3,
		WebGLRenderer
	} from 'three';
	import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
	import { firstSegment, parseGcode, TRAVEL, typeColor, type SegmentSet } from './parse';

	let { text, zStretch = 1 }: { text: string; zStretch?: number } = $props();

	const parsed = $derived(parseGcode(text));
	const layerCount = $derived(parsed.layerZ.length);
	const typeNames = $derived([...parsed.types.keys()]);

	let range = $state<[number, number]>([0, 0]);
	let showTravel = $state(false);
	let hidden = $state<Record<string, boolean>>({});
	let stretch = $state(1);
	let canvas = $state<HTMLCanvasElement>();
	let error = $state('');

	$effect(() => {
		range = [0, Math.max(0, layerCount - 1)];
		stretch = zStretch;
	});

	type Obj = { line: LineSegments; set: SegmentSet; name: string };
	let objs: Obj[] = [];
	let group: Group;
	let renderer: WebGLRenderer;
	let camera: PerspectiveCamera;
	let controls: OrbitControls;
	let scene: Scene;
	let raf = 0;

	function draw() {
		if (!renderer || raf) return;
		raf = requestAnimationFrame(() => {
			raf = 0;
			renderer.render(scene, camera);
		});
	}

	function build() {
		for (const o of objs) {
			group.remove(o.line);
			o.line.geometry.dispose();
			(o.line.material as LineBasicMaterial).dispose();
		}
		objs = [];
		const add = (name: string, set: SegmentSet, opacity = 1) => {
			const geo = new BufferGeometry();
			geo.setAttribute('position', new BufferAttribute(set.positions, 3));
			const mat = new LineBasicMaterial({
				color: new Color(typeColor(name)),
				transparent: opacity < 1,
				opacity
			});
			const line = new LineSegments(geo, mat);
			line.frustumCulled = false;
			group.add(line);
			objs.push({ line, set, name });
		};
		for (const [name, set] of parsed.types) add(name, set);
		add(TRAVEL, parsed.travel, 0.45);
		applyRange();
		fit();
	}

	function applyRange() {
		if (!group) return;
		const [lo, hi] = range;
		for (const o of objs) {
			const a = firstSegment(o.set, lo);
			const b = firstSegment(o.set, hi + 1);
			o.line.geometry.setDrawRange(a * 2, (b - a) * 2);
			o.line.visible = o.name === TRAVEL ? showTravel : !hidden[o.name];
		}
		group.scale.z = stretch;
		draw();
	}

	/** Frame the camera on the selected layers. */
	function fit() {
		if (!camera) return;
		const [lo, hi] = range;
		const zs = parsed.layerZ;
		const z0 = (zs[lo] ?? 0) - (lo === 0 ? zs[0] : 0);
		const z1 = (zs[hi] ?? 0) + 0.1;
		const c = new Vector3(
			(parsed.min[0] + parsed.max[0]) / 2,
			(parsed.min[1] + parsed.max[1]) / 2,
			((z0 + z1) / 2) * stretch
		);
		const r =
			Math.max(parsed.max[0] - parsed.min[0], parsed.max[1] - parsed.min[1], (z1 - z0) * stretch) *
			0.9;
		camera.position.copy(c).add(new Vector3(1, -1.3, 0.8).normalize().multiplyScalar(r * 2.3));
		controls.target.copy(c);
		camera.near = r / 100;
		camera.far = r * 100;
		camera.updateProjectionMatrix();
		controls.update();
		draw();
	}

	$effect(() => {
		if (!canvas) return;
		try {
			renderer = new WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
		} catch (e) {
			error = `WebGL unavailable: ${e instanceof Error ? e.message : e}`;
			return;
		}
		renderer.setPixelRatio(window.devicePixelRatio);
		scene = new Scene();
		scene.background = new Color('#14161a');
		camera = new PerspectiveCamera(40, 1, 0.1, 5000);
		camera.up.set(0, 0, 1);
		group = new Group();
		scene.add(group);
		controls = new OrbitControls(camera, canvas);
		controls.addEventListener('change', draw);
		const ro = new ResizeObserver(() => {
			const w = canvas!.clientWidth;
			const h = canvas!.clientHeight;
			renderer.setSize(w, h, false);
			camera.aspect = w / Math.max(1, h);
			camera.updateProjectionMatrix();
			draw();
		});
		ro.observe(canvas);
		return () => {
			ro.disconnect();
			controls.dispose();
			for (const o of objs) {
				o.line.geometry.dispose();
				(o.line.material as LineBasicMaterial).dispose();
			}
			objs = [];
			renderer.dispose();
			cancelAnimationFrame(raf);
			raf = 0;
			renderer = undefined as unknown as WebGLRenderer;
		};
	});

	// Rebuild when the G-code (or scene) changes; re-apply on every control change.
	$effect(() => {
		void parsed;
		if (renderer) build();
	});
	$effect(() => {
		void range;
		void showTravel;
		void hidden;
		void stretch;
		applyRange();
	});
</script>

<div class="viewer" data-testid="gcode-viewer">
	<div class="stage" {@attach fillHeight()}>
		<canvas bind:this={canvas} aria-label="G-code layer preview"></canvas>
		{#if error}<p class="err">{error}</p>{/if}
	</div>
	<div class="panel">
		<Slider
			label="Layers"
			bind:value={range}
			min={0}
			max={Math.max(1, layerCount - 1)}
			step={1}
			format={(n) => `${n + 1}`}
			disabled={layerCount < 2}
		/>
		<p class="meta">
			{layerCount} layers, Z {parsed.layerZ[range[0]]?.toFixed(2) ?? '-'} to
			{parsed.layerZ[range[1]]?.toFixed(2) ?? '-'} mm
		</p>
		<Slider
			label="Z stretch"
			bind:value={stretch}
			min={1}
			max={20}
			step={1}
			format={(n) => `${n}x`}
		/>
		<Button size="sm" variant="tonal" onclick={fit}>Zoom to layers</Button>
		<Checkbox bind:checked={showTravel}>Travel moves</Checkbox>
		<ul class="legend">
			{#each typeNames as name (name)}
				<li>
					<Checkbox
						checked={!hidden[name]}
						oncheckedchange={(c) => (hidden = { ...hidden, [name]: !c })}
					>
						<span class="sw" style:background={typeColor(name)}></span>{name}
					</Checkbox>
				</li>
			{/each}
		</ul>
	</div>
</div>

<style>
	.viewer {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 16rem;
		gap: 1rem;
	}
	.stage {
		position: relative;
		min-height: 28rem;
		border-radius: 0.5rem;
		overflow: hidden;
	}
	canvas {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		display: block;
	}
	.panel {
		display: grid;
		gap: 0.75rem;
		align-content: start;
	}
	.meta {
		margin: 0;
		font-size: 0.85rem;
		opacity: 0.7;
	}
	.legend {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.25rem;
	}
	.sw {
		display: inline-block;
		width: 0.75rem;
		height: 0.75rem;
		border-radius: 2px;
		margin-right: 0.4rem;
	}
	.err {
		position: absolute;
		inset: 1rem;
		color: #ff8a8a;
	}
	@media (max-width: 800px) {
		.viewer {
			grid-template-columns: 1fr;
		}
	}
</style>
