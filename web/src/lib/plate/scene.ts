import {
	AmbientLight,
	BoxGeometry,
	BufferAttribute,
	BufferGeometry,
	Box3,
	DirectionalLight,
	EdgesGeometry,
	GridHelper,
	Group,
	LineBasicMaterial,
	LineSegments,
	Mesh,
	MeshStandardMaterial,
	Object3D,
	PerspectiveCamera,
	Scene,
	Vector3,
	WebGLRenderer,
	Color
} from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import { STLExporter } from 'three/examples/jsm/exporters/STLExporter.js';
import { ThreeMFLoader } from 'three/examples/jsm/loaders/3MFLoader.js';
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js';

export type Bed = { x: number; y: number; z: number };
export type Vec3 = { x: number; y: number; z: number };
/** Model transform in bed coordinates (mm, degrees). `pos` is the model's bounding-box centre. */
export type Transform = { pos: Vec3; rot: Vec3; scale: Vec3 };

export const identity = (): Transform => ({
	pos: { x: 0, y: 0, z: 0 },
	rot: { x: 0, y: 0, z: 0 },
	scale: { x: 1, y: 1, z: 1 }
});

const DEG = Math.PI / 180;

/** Merge every mesh in a loaded object into one geometry in the object's own space. */
function mergeToGeometry(root: Object3D): BufferGeometry {
	root.updateMatrixWorld(true);
	const parts: Float32Array[] = [];
	root.traverse((o) => {
		const m = o as Mesh;
		if (!m.isMesh) return;
		const g = m.geometry.clone().applyMatrix4(m.matrixWorld).toNonIndexed();
		parts.push(g.getAttribute('position').array as Float32Array);
	});
	const total = parts.reduce((n, p) => n + p.length, 0);
	if (!total) throw new Error('No geometry found in model');
	const pos = new Float32Array(total);
	let off = 0;
	for (const p of parts) {
		pos.set(p, off);
		off += p.length;
	}
	const geo = new BufferGeometry();
	geo.setAttribute('position', new BufferAttribute(pos, 3));
	geo.computeVertexNormals();
	return geo;
}

export async function loadGeometry(file: File): Promise<BufferGeometry> {
	const ext = file.name.toLowerCase().split('.').pop();
	const buf = await file.arrayBuffer();
	let geo: BufferGeometry;
	if (ext === '3mf') geo = mergeToGeometry(new ThreeMFLoader().parse(buf));
	else if (ext === 'obj')
		geo = mergeToGeometry(new OBJLoader().parse(new TextDecoder().decode(buf)));
	else geo = new STLLoader().parse(buf);
	// Own-space origin at the bounding-box centre so rotation/scale pivot about it.
	geo.computeBoundingBox();
	const c = geo.boundingBox!.getCenter(new Vector3());
	geo.translate(-c.x, -c.y, -c.z);
	geo.computeBoundingBox();
	if (!geo.getAttribute('normal')) geo.computeVertexNormals();
	return geo;
}

/** three.js plate scene: Z-up, bed spans (0..x, 0..y), build volume rises to z. */
export class PlateScene {
	private renderer: WebGLRenderer;
	private scene = new Scene();
	private camera = new PerspectiveCamera(40, 1, 1, 10000);
	private controls: OrbitControls;
	private bedGroup = new Group();
	private mesh: Mesh | null = null;
	private raf = 0;
	private ro: ResizeObserver;
	bed: Bed = { x: 220, y: 220, z: 250 };

	constructor(private host: HTMLElement) {
		this.renderer = new WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
		this.renderer.setPixelRatio(window.devicePixelRatio);
		host.appendChild(this.renderer.domElement);
		this.scene.background = new Color(0x1c1f26);
		this.scene.add(new AmbientLight(0xffffff, 0.8));
		const sun = new DirectionalLight(0xffffff, 1.6);
		sun.position.set(-200, -300, 500);
		this.scene.add(sun);
		this.scene.add(this.bedGroup);
		this.camera.up.set(0, 0, 1);
		this.controls = new OrbitControls(this.camera, this.renderer.domElement);
		this.controls.enableDamping = false;
		this.controls.addEventListener('change', () => this.draw());
		this.ro = new ResizeObserver(() => this.resize());
		this.ro.observe(host);
		this.setBed(this.bed);
		this.resize();
	}

	setBed(bed: Bed) {
		this.bed = bed;
		this.bedGroup.clear();
		const plate = new Mesh(
			new BoxGeometry(bed.x, bed.y, 2),
			new MeshStandardMaterial({ color: 0x2c3340 })
		);
		plate.position.set(bed.x / 2, bed.y / 2, -1);
		this.bedGroup.add(plate);
		const grid = new GridHelper(
			Math.max(bed.x, bed.y),
			Math.max(bed.x, bed.y) / 10,
			0x6b7587,
			0x3d4554
		);
		grid.rotation.x = Math.PI / 2;
		grid.position.set(bed.x / 2, bed.y / 2, 0.1);
		grid.scale.set(bed.x / Math.max(bed.x, bed.y), 1, bed.y / Math.max(bed.x, bed.y));
		this.bedGroup.add(grid);
		const vol = new LineSegments(
			new EdgesGeometry(new BoxGeometry(bed.x, bed.y, bed.z)),
			new LineBasicMaterial({ color: 0x5b8def })
		);
		vol.position.set(bed.x / 2, bed.y / 2, bed.z / 2);
		this.bedGroup.add(vol);
		this.frame();
	}

	/** Reset the camera to look at the plate from the front-left. */
	frame() {
		const { x, y, z } = this.bed;
		const d = Math.max(x, y, z) * 2.2;
		this.controls.target.set(x / 2, y / 2, z / 4);
		this.camera.position.set(x / 2 - d * 0.5, y / 2 - d * 0.9, d * 0.7);
		this.controls.update();
		this.draw();
	}

	/** Look at a box (the model) from the front-left, close enough that it fills most of the view. */
	frameOn(b: Box3) {
		const c = new Vector3();
		b.getCenter(c);
		const s = new Vector3();
		b.getSize(s);
		// fit the bounding sphere in the narrower of the two fields of view, with a margin around it
		const r = Math.max(s.length() / 2, 10);
		const v = (this.camera.fov * Math.PI) / 180;
		const h = 2 * Math.atan(Math.tan(v / 2) * this.camera.aspect);
		const d = (r / Math.sin(Math.min(v, h) / 2)) * 1.9;
		const dir = new Vector3(-0.5, -0.9, 0.6).normalize();
		this.controls.target.copy(c);
		this.camera.position.copy(c).addScaledVector(dir, d);
		this.controls.update();
		this.draw();
	}

	setGeometry(geo: BufferGeometry | null) {
		if (this.mesh) {
			this.scene.remove(this.mesh);
			this.mesh.geometry.dispose();
			this.mesh = null;
		}
		if (geo) {
			this.mesh = new Mesh(
				geo,
				new MeshStandardMaterial({ color: 0xe8a33d, roughness: 0.6, metalness: 0.1 })
			);
			this.scene.add(this.mesh);
		}
		this.draw();
	}

	private apply(m: Mesh, t: Transform) {
		m.position.set(t.pos.x, t.pos.y, t.pos.z);
		m.rotation.set(t.rot.x * DEG, t.rot.y * DEG, t.rot.z * DEG, 'XYZ');
		m.scale.set(t.scale.x, t.scale.y, t.scale.z);
		m.updateMatrixWorld(true);
	}

	/** Exact world bounding box for a transform (computed from vertices, not the rotated AABB). */
	bounds(t: Transform): Box3 | null {
		if (!this.mesh) return null;
		this.apply(this.mesh, t);
		return new Box3().setFromObject(this.mesh, true);
	}

	setTransform(t: Transform) {
		if (!this.mesh) return;
		this.apply(this.mesh, t);
		this.draw();
	}

	setOutOfBounds(bad: boolean) {
		if (!this.mesh) return;
		(this.mesh.material as MeshStandardMaterial).color.set(bad ? 0xe5484d : 0xe8a33d);
		this.draw();
	}

	/** Binary STL of the transformed geometry (vertices baked into bed coordinates). */
	exportSTL(t: Transform): ArrayBuffer {
		if (!this.mesh) throw new Error('No model loaded');
		this.apply(this.mesh, t);
		const view = new STLExporter().parse(this.mesh, { binary: true }) as DataView;
		return view.buffer.slice(view.byteOffset, view.byteOffset + view.byteLength) as ArrayBuffer;
	}

	private resize() {
		const w = this.host.clientWidth || 1;
		const h = this.host.clientHeight || 1;
		this.renderer.setSize(w, h);
		this.camera.aspect = w / h;
		this.camera.updateProjectionMatrix();
		this.draw();
	}

	draw() {
		cancelAnimationFrame(this.raf);
		this.raf = requestAnimationFrame(() => this.renderer.render(this.scene, this.camera));
	}

	dispose() {
		cancelAnimationFrame(this.raf);
		this.ro.disconnect();
		this.controls.dispose();
		this.setGeometry(null);
		this.renderer.dispose();
		this.renderer.domElement.remove();
	}
}
