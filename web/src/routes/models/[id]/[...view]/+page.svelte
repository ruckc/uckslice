<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { Callout, Breadcrumbs, Button, EmptyState, Page, Tabs } from '@ruckc/truss-ui';
	import { api, type Printer } from '../../../../lib/api';
	import { catalogApi, fmtBytes, type ModelDetail } from '../../../../lib/catalog';
	import { isActive, jobsApi, type ApiJob } from '../../../../lib/jobs';
	import SliceWorkspace from '../../../../lib/model/SliceWorkspace.svelte';
	import LaserWorkspace from '../../../../lib/model/LaserWorkspace.svelte';
	import CncWorkspace from '../../../../lib/model/CncWorkspace.svelte';
	import OverprintWorkspace from '../../../../lib/model/OverprintWorkspace.svelte';
	import { overprintParts, type OverprintPart } from '../../../../lib/overprint';
	import ModelDetails from '../../../../lib/model/ModelDetails.svelte';

	/** A catalog model's one page. Paths (one route, so the page and its 3D bed stay put while the view changes):
	 *   /models/<id>             the workspace: slice a 3D model, or make a laser job from a design
	 *   /models/<id>/jobs/<job>  the workspace with one of its slices: status, G-code, sending to a printer
	 *   /models/<id>/details     name, folder, tags, notes, G-code versions, prints
	 *   /models/<id>/overprint   a multi-part 3MF printed colour after colour (overprint jobs open here too)
	 * The old /models/<id>/slice and /models/<id>/laser go to the workspace; /jobs/<job> comes here. */
	const id = $derived(page.params.id ?? '');
	const parts = $derived((page.params.view ?? '').split('/').filter(Boolean));
	const tab = $derived(
		parts[0] === 'details' ? 'details' : parts[0] === 'overprint' ? 'overprint' : 'work'
	);
	const jobId = $derived(parts[0] === 'jobs' && /^\d+$/.test(parts[1] ?? '') ? parts[1] : null);

	let m = $state<ModelDetail | null>(null);
	let error = $state('');
	let printers = $state<(Printer & { tools?: string[] })[]>([]);
	let file = $state<File | null>(null);
	let fileError = $state('');
	let fileKey = '';
	let job = $state<ApiJob | null>(null);
	let gcode = $state<string | null>(null);

	// unknown views, and the old slice and laser pages, land on the workspace
	$effect(() => {
		const p = parts;
		const known =
			p.length === 0 ||
			(p.length === 1 && (p[0] === 'details' || p[0] === 'overprint')) ||
			(p.length === 2 && p[0] === 'jobs' && /^\d+$/.test(p[1]));
		if (!known) void goto(`/models/${id}`, { replaceState: true });
	});

	async function load() {
		try {
			m = await catalogApi.model(id);
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}
	$effect(() => {
		void id;
		m = null;
		void load();
	});
	$effect(() => {
		api.printers().then((r) => (printers = r.data));
	});
	// a multi-part 3MF (terrainprint's overprint export): its parts, for the Overprint tab
	let opParts = $state<OverprintPart[]>([]);
	let opKey = '';
	$effect(() => {
		const cur = m;
		if (!cur || cur.kind !== 'mesh') return;
		const key = `${cur.id}:${cur.sha256}`;
		if (opKey === key) return;
		opKey = key;
		opParts = [];
		void overprintParts(cur).then((p) => {
			if (opKey === key) opParts = p;
		});
	});
	// an overprint job (/models/<id>/jobs/<job>) shows in the Overprint workspace
	const overprintView = $derived(
		tab === 'overprint' ||
			(tab === 'work' && !!(job as (ApiJob & { overprint?: unknown }) | null)?.overprint)
	);
	// the mesh for the bed (STEP/AMF arrive as STL); a rename or a new version doesn't reload it unless the file changed
	$effect(() => {
		const cur = m;
		if (!cur || cur.kind !== 'mesh' || cur.benchmark) return;
		const key = `${cur.id}:${cur.sha256}`;
		if (fileKey === key) return;
		fileKey = key;
		file = null;
		fileError = '';
		catalogApi
			.mesh(cur)
			.then((f) => (file = f))
			.catch((e) => (fileError = e instanceof Error ? e.message : String(e)));
	});

	// the selected slice, polled while it slices or uploads; its G-code once done
	async function loadJob() {
		const jid = jobId;
		if (!jid) return;
		try {
			const j = await jobsApi.get(jid);
			if (jid !== jobId) return;
			if (j.model_id !== null && String(j.model_id) !== id) {
				// another model's job: its own page
				await goto(`/models/${j.model_id}/jobs/${j.id}`, { replaceState: true });
				return;
			}
			job = j;
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}
	$effect(() => {
		const jid = jobId;
		if (String(job?.id ?? '') !== jid) {
			job = null;
			gcode = null;
		}
		if (jid) void loadJob();
	});
	$effect(() => {
		if (!job || !isActive(job)) return;
		const t = setInterval(loadJob, 2000);
		return () => clearInterval(t);
	});
	$effect(() => {
		const j = job;
		if (j?.status !== 'done' || gcode !== null) return;
		jobsApi
			.gcode(j.id)
			.then((t) => {
				if (job?.id === j.id) gcode = t;
			})
			.catch((e) => (error = `Could not load the G-code: ${e.message}`));
	});

	const crumbs = $derived([
		{ label: 'Models', href: '/models' },
		...(m?.folder_path ?? []).map((f) => ({ label: f.name, href: `/models/folders/${f.id}` })),
		{ label: m?.name ?? id, href: `/models/${id}` }
	]);
	const tabs = $derived([
		{ id: 'work', label: m?.kind === 'mesh' ? 'Slice' : m?.kind === 'cnc' ? 'CNC' : 'Laser' },
		...(opParts.length ? [{ id: 'overprint', label: 'Overprint' }] : []),
		{ id: 'details', label: 'Details' }
	]);
	const subtitle = $derived(
		m ? `${m.filename} · ${fmtBytes(m.size_bytes)}${m.benchmark ? ' · calibration model' : ''}` : ''
	);
	// the Slice/Laser tab returns to the slice that was open
	let workPath = $state('');
	$effect(() => {
		if (tab === 'work' && !overprintView) workPath = page.url.pathname;
	});
	const workspace = {
		onsliced: (jid: number) => {
			void goto(`/models/${id}/jobs/${jid}`);
			void load(); // a new G-code version
		},
		onjobchange: () => void loadJob(),
		onclose: () => void goto(`/models/${id}`),
		ondeleted: () => {
			void goto(`/models/${id}`);
			void load();
		}
	};
</script>

<Page title={m?.name ?? `Model ${id}`} {subtitle}>
	{#if error && !m}
		<EmptyState title="Model not found" description={error}>
			{#snippet actions()}
				<Button href="/models">Back to the catalog</Button>
			{/snippet}
		</EmptyState>
	{:else}
		{#if error}<Callout intent="danger" title="Error">{error}</Callout>{/if}
		<Breadcrumbs items={crumbs} />
		<Tabs
			{tabs}
			value={overprintView ? 'overprint' : tab}
			label="Model"
			panel={false}
			onchange={(t) =>
				goto(
					t === 'details'
						? `/models/${id}/details`
						: t === 'overprint'
							? `/models/${id}/overprint`
							: workPath.startsWith(`/models/${id}/`) || workPath === `/models/${id}`
								? workPath
								: `/models/${id}`
				)}
		/>
		<div class="body">
			{#if m}
				{#if tab === 'details'}
					<ModelDetails model={m} {printers} onchange={load} />
				{:else if overprintView}
					<OverprintWorkspace
						model={m}
						parts={opParts}
						{printers}
						{job}
						{...workspace}
						onclose={() => void goto(`/models/${id}/overprint`)}
					/>
				{:else if m.kind === 'mesh'}
					<SliceWorkspace model={m} {file} {fileError} {printers} {job} {gcode} {...workspace} />
				{:else if m.kind === 'cnc'}
					<CncWorkspace model={m} {printers} {job} {...workspace} />
				{:else}
					<LaserWorkspace model={m} {printers} {job} {gcode} {...workspace} />
				{/if}
			{/if}
		</div>
	{/if}
</Page>

<style>
	.body {
		margin-top: 1rem;
	}
</style>
