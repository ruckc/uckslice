<script lang="ts">
	import {
		BoxGeometry,
		BufferGeometry,
		Color,
		EdgesGeometry,
		Float32BufferAttribute,
		Group,
		LineBasicMaterial,
		LineSegments,
		PerspectiveCamera,
		Scene,
		Vector3,
		WebGLRenderer
	} from 'three';
	import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
	import { fillHeight } from './fillHeight';
	import { stockFootprint, type CncOrigin, type CncSegment, type Stock } from './cnc';

	/** A CNC toolpath in 3D: cuts coloured by depth (light near the surface, orange at the deepest), rapids faint,
	 * the stock as a box from its top (Z0) down, and the origin as a cross. mm from the work origin, Z up. */
	let {
		segments,
		stock = null,
		origin = 'stock-top-center'
	}: { segments: CncSegment[]; stock?: Stock | null; origin?: CncOrigin } = $props();

	let canvas = $state<HTMLCanvasElement>();
	let error = $state('');
	let renderer: WebGLRenderer | undefined;
	let scene: Scene;
	let camera: PerspectiveCamera;
	let controls: OrbitControls;
	let group: Group;
	let raf = 0;
	const draw = () => {
		if (!renderer || raf) return;
		raf = requestAnimationFrame(() => {
			raf = 0;
			renderer?.render(scene, camera);
		});
	};

	$effect(() => {
		if (!canvas) return;
		try {
			renderer = new WebGLRenderer({ canvas, antialias: true });
		} catch (e) {
			error = `WebGL unavailable: ${e instanceof Error ? e.message : e}`;
			return;
		}
		renderer.setPixelRatio(window.devicePixelRatio);
		scene = new Scene();
		scene.background = new Color('#14161a');
		camera = new PerspectiveCamera(40, 1, 0.1, 10000);
		camera.up.set(0, 0, 1);
		group = new Group();
		scene.add(group);
		controls = new OrbitControls(camera, canvas);
		controls.addEventListener('change', draw);
		const c = canvas;
		const ro = new ResizeObserver(() => {
			renderer?.setSize(c.clientWidth, c.clientHeight, false);
			camera.aspect = c.clientWidth / Math.max(1, c.clientHeight);
			camera.updateProjectionMatrix();
			draw();
		});
		ro.observe(c);
		return () => {
			ro.disconnect();
			controls.dispose();
			clear();
			renderer?.dispose();
			renderer = undefined;
			cancelAnimationFrame(raf);
			raf = 0;
		};
	});

	function clear() {
		for (const o of [...(group?.children ?? [])]) {
			const l = o as LineSegments;
			l.geometry.dispose();
			(l.material as LineBasicMaterial).dispose();
			group.remove(o);
		}
	}

	function lines(pos: number[], col: number[] | null, color: string, opacity = 1) {
		const g = new BufferGeometry();
		g.setAttribute('position', new Float32BufferAttribute(pos, 3));
		if (col) g.setAttribute('color', new Float32BufferAttribute(col, 3));
		const m = new LineBasicMaterial({
			color: col ? 0xffffff : color,
			vertexColors: !!col,
			transparent: opacity < 1,
			opacity
		});
		group.add(new LineSegments(g, m));
	}

	$effect(() => {
		const segs = segments;
		const st = stock;
		const org = origin;
		if (!renderer || !group) return;
		clear();
		let zMin = 0;
		for (const s of segs) if (s[6]) zMin = Math.min(zMin, s[2], s[5]);
		const shallow = new Color('#9fd3ff');
		const deep = new Color('#ff8a3d');
		const cut: number[] = [];
		const cols: number[] = [];
		const rapid: number[] = [];
		const tmp = new Color();
		for (const s of segs) {
			if (s[6]) {
				cut.push(s[0], s[1], s[2], s[3], s[4], s[5]);
				for (const z of [s[2], s[5]]) {
					tmp.lerpColors(shallow, deep, zMin < 0 ? Math.min(1, Math.max(0, z / zMin)) : 0);
					cols.push(tmp.r, tmp.g, tmp.b);
				}
			} else rapid.push(s[0], s[1], s[2], s[3], s[4], s[5]);
		}
		if (cut.length) lines(cut, cols, '#fff');
		if (rapid.length) lines(rapid, null, '#7d8796', 0.35);
		const box = { lo: new Vector3(-10, -10, -5), hi: new Vector3(10, 10, 5) };
		if (st) {
			const [x0, y0, x1, y1] = stockFootprint(org, st);
			const e = new EdgesGeometry(new BoxGeometry(x1 - x0, y1 - y0, st.z));
			e.translate((x0 + x1) / 2, (y0 + y1) / 2, -st.z / 2);
			group.add(new LineSegments(e, new LineBasicMaterial({ color: '#5b8def' })));
			box.lo.set(x0, y0, -st.z);
			box.hi.set(x1, y1, 0);
		}
		for (const s of segs) {
			box.lo.min(new Vector3(Math.min(s[0], s[3]), Math.min(s[1], s[4]), Math.min(s[2], s[5])));
			box.hi.max(new Vector3(Math.max(s[0], s[3]), Math.max(s[1], s[4]), Math.max(s[2], s[5])));
		}
		// the origin
		const k = Math.max(box.hi.x - box.lo.x, box.hi.y - box.lo.y) * 0.06 + 2;
		lines([-k, 0, 0, k, 0, 0, 0, -k, 0, 0, k, 0, 0, 0, 0, 0, 0, k], null, '#e6e6e6');
		// frame the toolpath and stock from the front-left
		const c = box.lo.clone().add(box.hi).multiplyScalar(0.5);
		const r = Math.max(box.hi.clone().sub(box.lo).length() / 2, 10);
		const v = (camera.fov * Math.PI) / 180;
		const h = 2 * Math.atan(Math.tan(v / 2) * camera.aspect);
		const d = (r / Math.sin(Math.min(v, h) / 2)) * 1.3;
		controls.target.copy(c);
		camera.position.copy(c).addScaledVector(new Vector3(-0.5, -0.9, 0.7).normalize(), d);
		camera.near = r / 100;
		camera.far = r * 100;
		camera.updateProjectionMatrix();
		controls.update();
		draw();
	});
</script>

<div class="stage" {@attach fillHeight()}>
	<canvas bind:this={canvas} aria-label="CNC toolpath preview" data-testid="cnc-canvas"></canvas>
	{#if error}<p class="err">{error}</p>{/if}
</div>

<style>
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
	.err {
		position: absolute;
		inset: 1rem;
		color: #ff8a8a;
	}
</style>
