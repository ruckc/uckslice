<script lang="ts">
	import {
		Badge,
		Button,
		DataTable,
		Dialog,
		EmptyState,
		FileUpload,
		Input,
		MenuButton,
		Page,
		Panel,
		SearchField,
		ToggleChip,
		Tree,
		toasts,
		type Column,
		type MenuEntry,
		type TreeNode
	} from '@ruckc/truss-ui';
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { catalogApi, fmtBytes, fmtTime, type FolderNode, type Model } from './catalog';
	import { BENCH_NAMES } from './benchmarks';

	/** The catalog: one tree of folders and model files (search in its title bar), and the selected folder's models
	 * with stats. What is shown comes from the URL: /models (all), /models/unfiled or /models/folders/<id>. */
	let { view }: { view: 'all' | 'unfiled' | number } = $props();

	type Row = Model & {
		key: string;
		folder: string;
		tagList: string;
		result: string;
		thumb: string;
	};

	let folders = $state<FolderNode[]>([]);
	let counts = $state({ unfiled: 0, total: 0 });
	let tags = $state<{ tag: string; models: number }[]>([]);
	let models = $state<Model[]>([]); // every model matching the search and tags (the tree and the table)
	let expanded = $state<string[]>([]);
	let activeTags = $state<string[]>([]);
	let query = $state('');
	let error = $state('');
	let loaded = $state(false);
	// dialogs
	let folderDialog = $state<{
		mode: 'create' | 'rename';
		folder?: FolderNode;
		parent: number | null;
	} | null>(null);
	let folderName = $state('');
	let deleting = $state<FolderNode | null>(null);

	const selected = $derived(typeof view === 'number' ? `f:${view}` : view);
	const folderId = $derived(typeof view === 'number' ? view : null);
	const href = (id: string) =>
		id === 'all'
			? '/models'
			: id === 'unfiled'
				? '/models/unfiled'
				: `/models/folders/${id.slice(2)}`;
	const flatten = (ns: FolderNode[]): FolderNode[] =>
		ns.flatMap((n) => [n, ...flatten(n.children)]);
	const byId = $derived<Record<number, FolderNode>>(
		Object.fromEntries(flatten(folders).map((f) => [f.id, f]))
	);
	// new folders and uploads go here; never into a locked folder (Calibration): there they go to the top level
	const targetFolder = $derived(folderId !== null && byId[folderId]?.locked ? null : folderId);
	const searching = $derived(query.trim() !== '' || activeTags.length > 0);
	const title = $derived(
		view === 'all' ? 'All models' : view === 'unfiled' ? 'Unfiled' : (byId[view]?.name ?? 'Folder')
	);

	const modelNode = (m: Model): TreeNode => ({ id: `m:${m.id}`, label: m.name, data: m });
	/** Folders hold their subfolders, then their models; while searching, only folders with matches show. */
	function folderNode(f: FolderNode): TreeNode | null {
		const kids = f.children.map(folderNode).filter((n): n is TreeNode => n !== null);
		const files = models.filter((m) => m.folder_id === f.id).map(modelNode);
		if (searching && !kids.length && !files.length) return null;
		return {
			id: `f:${f.id}`,
			label: f.name,
			badge: f.models || undefined,
			data: f,
			children: [...kids, ...files]
		};
	}
	const nodes = $derived<TreeNode[]>([
		{ id: 'all', label: 'All models', badge: counts.total },
		...folders.map(folderNode).filter((n): n is TreeNode => n !== null),
		{
			id: 'unfiled',
			label: 'Unfiled',
			badge: counts.unfiled || undefined,
			children: models.filter((m) => m.folder_id === null).map(modelNode)
		}
	]);
	// while searching, open every folder so the matches are visible
	$effect(() => {
		if (searching) expanded = nodes.filter((n) => n.children?.length).flatMap(openIds);
	});
	function openIds(n: TreeNode): string[] {
		return [n.id, ...(n.children ?? []).filter((c) => c.children?.length).flatMap(openIds)];
	}

	/** Ids of a folder and everything under it. */
	function subtree(id: number): number[] {
		const f = byId[id];
		return f ? [id, ...flatten(f.children).map((c) => c.id)] : [id];
	}
	const shown = $derived(
		view === 'all'
			? models
			: view === 'unfiled'
				? models.filter((m) => m.folder_id === null)
				: models.filter((m) => m.folder_id !== null && subtree(view).includes(m.folder_id))
	);

	async function loadTree() {
		const [f, t] = await Promise.all([catalogApi.folders(), catalogApi.tags()]);
		folders = f.folders;
		counts = { unfiled: f.unfiled, total: f.total };
		tags = t;
		const kept = activeTags.filter((a) => t.some((x) => x.tag === a));
		if (kept.length !== activeTags.length) activeTags = kept;
	}
	async function loadModels() {
		try {
			models = await catalogApi.models({ tags: activeTags, q: query.trim() || undefined });
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
		loaded = true;
	}
	const refresh = () => Promise.all([loadTree(), loadModels()]).catch((e) => (error = String(e)));
	$effect(() => {
		void activeTags.length;
		untrack(() => void refresh()); // refresh reads (and loadTree prunes) activeTags: only the tags trigger it
	});

	async function run(fn: () => Promise<unknown>, ok?: string) {
		try {
			await fn();
			if (ok) toasts.success(ok);
			await refresh();
			return true;
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
			return false;
		}
	}

	// --- folders ------------------------------------------------------------------------------------------------
	function openCreate() {
		folderName = '';
		folderDialog = { mode: 'create', parent: targetFolder };
	}
	async function saveFolder() {
		const d = folderDialog;
		const name = folderName.trim();
		if (!d || !name) return;
		if (d.mode === 'create') {
			const ok = await run(async () => {
				const f = await catalogApi.createFolder(name, d.parent);
				if (d.parent != null) expanded = [...new Set([...expanded, `f:${d.parent}`])];
				await goto(href(`f:${f.id}`));
			}, `Folder “${name}” created`);
			if (ok) folderDialog = null;
		} else if (d.folder && name !== d.folder.name) {
			const ok = await run(() => catalogApi.renameFolder(d.folder!.id, name), 'Renamed');
			if (ok) folderDialog = null;
		} else folderDialog = null;
	}
	async function confirmDelete() {
		const f = deleting;
		if (!f) return;
		const ok = await run(async () => {
			await catalogApi.deleteFolder(f.id);
			if (folderId !== null && subtree(f.id).includes(folderId))
				await goto(f.parent_id ? href(`f:${f.parent_id}`) : '/models');
		}, `Folder “${f.name}” deleted`);
		if (ok) deleting = null;
	}
	function folderItems(f: FolderNode): MenuEntry[] {
		return [
			{
				label: 'New subfolder…',
				onselect: () => {
					folderName = '';
					folderDialog = { mode: 'create', parent: f.id };
				}
			},
			{
				label: 'Rename…',
				onselect: () => {
					folderName = f.name;
					folderDialog = { mode: 'rename', folder: f, parent: f.parent_id };
				}
			},
			{
				label: 'Move to top level',
				disabled: f.parent_id === null,
				onselect: () => void run(() => catalogApi.moveFolder(f.id, null))
			},
			{ divider: true },
			{ label: 'Delete…', danger: true, onselect: () => (deleting = f) }
		];
	}
	const deleteSummary = $derived.by(() => {
		const f = deleting;
		if (!f) return '';
		const n = f.models;
		const s = f.children.length;
		const where = f.parent_id
			? `“${byId[f.parent_id]?.name ?? 'its parent'}”`
			: 'Unfiled and the top level';
		const parts = [
			n && `${n} model${n === 1 ? '' : 's'}`,
			s && `${s} subfolder${s === 1 ? '' : 's'}`
		].filter(Boolean);
		return parts.length
			? `Nothing is deleted with it: its ${parts.join(' and ')} move to ${where}.`
			: 'The folder is empty.';
	});

	// --- drag and drop: folders and models onto folders (or Unfiled) ----------------------------------------------
	const isFolder = (n: TreeNode) => n.id.startsWith('f:');
	const isModel = (n: TreeNode) => n.id.startsWith('m:');
	/** 3D models go to the slicer, laser designs (SVG, PNG, JPEG) to the laser page */
	const workHref = (m: Pick<Model, 'id' | 'kind'>) => `/models/${m.id}`;
	/** uckslice's own: the Calibration folder and the benchmark models in it can't be moved */
	const locked = (n: TreeNode) =>
		isFolder(n) ? !!(n.data as FolderNode).locked : isModel(n) && !!(n.data as Model).benchmark;
	function canDrop(sources: TreeNode[], target: TreeNode, position: 'before' | 'after' | 'inside') {
		if (!sources.every((s) => isFolder(s) || isModel(s))) return false;
		if (sources.some(locked)) return false;
		if (isFolder(target)) {
			const f = target.data as FolderNode;
			const into = position === 'inside' ? f : f.parent_id !== null ? byId[f.parent_id] : null;
			if (into?.locked) return false;
		}
		if (target.id === 'unfiled') return position === 'inside';
		if (isFolder(target)) return true;
		return false;
	}
	function ondrop(sources: TreeNode[], target: TreeNode, position: 'before' | 'after' | 'inside') {
		const into =
			target.id === 'unfiled'
				? null
				: position === 'inside'
					? (target.data as FolderNode).id
					: (target.data as FolderNode).parent_id;
		for (const s of sources) {
			if (isFolder(s)) void run(() => catalogApi.moveFolder((s.data as FolderNode).id, into));
			else void run(() => catalogApi.update((s.data as Model).id, { folder_id: into }));
		}
	}

	// --- uploads: one file goes on to the slicer, several stay here ------------------------------------------------
	async function onfiles(files: File[]) {
		let last: (Model & { created: boolean }) | null = null;
		for (const f of files) {
			try {
				last = await catalogApi.upload(f, targetFolder);
				toasts.success(
					last.created
						? `Added ${last.name}`
						: `${f.name} is already in the catalog as “${last.name}”`
				);
			} catch (e) {
				toasts.danger(e instanceof Error ? e.message : String(e));
			}
		}
		if (files.length === 1 && last) await goto(workHref(last));
		else await refresh();
	}

	const rows = $derived<Row[]>(
		shown.map((m) => ({
			...m,
			key: String(m.id),
			folder: m.folder_path.map((f) => f.name).join(' / ') || '—',
			tagList: m.tags.join(', '),
			result: `${m.stats.successes}/${m.stats.failures}`,
			thumb: ''
		}))
	);
	const columns: Column<Row>[] = [
		{ key: 'thumb', header: '', width: 64 },
		{ key: 'name', header: 'Model', sortable: true, flex: 3 },
		{ key: 'folder', header: 'Folder', sortable: true, flex: 2 },
		{ key: 'tagList', header: 'Tags', flex: 2 },
		{ key: 'versions', header: 'G-code', sortable: true, width: 90 },
		{ key: 'size_bytes', header: 'Size', sortable: true, width: 90 },
		{ key: 'result', header: 'Prints ✓/✗', width: 130 },
		{ key: 'updated_at', header: 'Updated', sortable: true, width: 170 },
		{ key: 'id', header: '', width: 90 }
	];
</script>

<Page
	title="Models"
	subtitle="Your catalog: upload a model, then slice it; every version and print is kept"
>
	{#if error}<p class="err" role="alert">{error}</p>{/if}
	<div class="layout">
		<Panel title="Catalog">
			{#snippet actions()}
				<div class="head">
					<SearchField
						aria-label="Search the catalog"
						placeholder="Search"
						bind:value={query}
						debounce={250}
						onsearch={() => void loadModels()}
						onclear={() => void loadModels()}
					/>
					<Button
						size="sm"
						variant="tonal"
						icon="folder-plus"
						tooltip="New folder"
						onclick={openCreate}
						data-testid="new-folder"
					>
						New folder
					</Button>
				</div>
			{/snippet}
			<Tree
				label="Catalog"
				{nodes}
				{selected}
				bind:expanded
				onselect={(n) => {
					if (isModel(n)) void goto(`/models/${(n.data as Model).id}`);
					else if (n.id !== selected) void goto(href(n.id));
				}}
				nodeMenu={(n) => (isFolder(n) && !locked(n) ? folderItems(n.data as FolderNode) : [])}
				draggable
				{canDrop}
				{ondrop}
			>
				{#snippet nodeActions(n)}
					{#if isFolder(n) && !locked(n)}
						<MenuButton
							label={`Actions for ${n.label}`}
							icon="more"
							iconOnly
							variant="minimal"
							size="sm"
							align="end"
							items={folderItems(n.data as FolderNode)}
						/>
					{/if}
				{/snippet}
			</Tree>
			<p class="hint">Drag models and folders to move them. Open a model to slice it.</p>
		</Panel>

		<div class="main">
			{#if tags.length}
				<div class="tags" role="group" aria-label="Filter by tag">
					{#each tags as t (t.tag)}
						<ToggleChip
							size="sm"
							check
							pressed={activeTags.includes(t.tag)}
							onchange={(on) =>
								(activeTags = on ? [...activeTags, t.tag] : activeTags.filter((x) => x !== t.tag))}
						>
							{t.tag} ({t.models})
						</ToggleChip>
					{/each}
				</div>
			{/if}
			<FileUpload
				label={`Add models to “${view === 'all' ? 'Unfiled' : title}”`}
				hint="3D models (STL, 3MF, OBJ, STEP, AMF) or laser designs (SVG, PNG, JPEG). One file opens in the slicer or the laser page; the same file twice is kept once"
				accept=".stl,.3mf,.obj,.step,.stp,.amf,.svg,.png,.jpg,.jpeg,.cnc,.nc"
				multiple
				list={false}
				{onfiles}
			/>
			{#if loaded && rows.length === 0}
				<EmptyState
					title={searching ? 'No models match' : 'No models here yet'}
					description="Upload a model above: it is added to the catalog, then opens in the slicer."
				/>
			{:else}
				<DataTable caption={title} {columns} {rows} rowKey={(r) => r.key} width="fill">
					{#snippet cell(row, column, text)}
						{#if column.key === 'thumb'}
							<a href={`/models/${row.id}`} class="thumb" aria-hidden="true" tabindex="-1">
								<img
									src={row.kind === 'vector'
										? catalogApi.fileUrl(row.id)
										: `/api/models/${row.id}/thumbnail`}
									alt=""
									loading="lazy"
									onerror={(e) =>
										((e.currentTarget as HTMLImageElement).style.visibility = 'hidden')}
								/>
							</a>
						{:else if column.key === 'name'}
							<a href={`/models/${row.id}`}>{row.name}</a>
							{#if row.kind === 'cnc'}<Badge intent="warning">
									CNC
								</Badge>{:else if row.kind !== 'mesh'}<Badge intent="warning">laser</Badge>{/if}
							{#if row.benchmark}<Badge intent="primary">
									{BENCH_NAMES[row.benchmark] ?? 'benchmark'}
								</Badge>{/if}
						{:else if column.key === 'size_bytes'}
							{fmtBytes(row.size_bytes)}
						{:else if column.key === 'tagList'}
							{#each row.tags as t (t)}<Badge intent="neutral">{t}</Badge>{/each}
						{:else if column.key === 'result'}
							{#if row.stats.prints === 0}
								<span class="muted">none</span>
							{:else}
								<Badge intent="success">✓ {row.stats.successes}</Badge>
								<Badge intent="danger">✗ {row.stats.failures}</Badge>
								{#if row.stats.unjudged}<Badge intent="warning">? {row.stats.unjudged}</Badge>{/if}
							{/if}
						{:else if column.key === 'updated_at'}
							{fmtTime(row.updated_at)}
						{:else if column.key === 'id'}
							<Button size="sm" variant="tonal" href={workHref(row)}>
								{row.kind === 'mesh' ? 'Slice' : 'Laser'}
							</Button>
						{:else}
							{text}
						{/if}
					{/snippet}
				</DataTable>
			{/if}
		</div>
	</div>
</Page>

<Dialog
	open={folderDialog !== null}
	title={folderDialog?.mode === 'rename'
		? 'Rename folder'
		: folderDialog?.parent != null
			? `New folder in “${byId[folderDialog.parent]?.name ?? ''}”`
			: 'New folder'}
	size="sm"
	onclose={() => (folderDialog = null)}
>
	<form
		id="folder-form"
		onsubmit={(e) => {
			e.preventDefault();
			void saveFolder();
		}}
	>
		<Input label="Name" bind:value={folderName} placeholder="Folder name" autofocus />
	</form>
	{#snippet footer()}
		<Button variant="minimal" onclick={() => (folderDialog = null)}>Cancel</Button>
		<Button type="submit" form="folder-form" intent="primary" disabled={!folderName.trim()}>
			{folderDialog?.mode === 'rename' ? 'Rename' : 'Create'}
		</Button>
	{/snippet}
</Dialog>

<Dialog
	open={deleting !== null}
	title={`Delete folder “${deleting?.name ?? ''}”?`}
	size="sm"
	onclose={() => (deleting = null)}
>
	<p>{deleteSummary}</p>
	{#snippet footer()}
		<Button variant="minimal" onclick={() => (deleting = null)}>Cancel</Button>
		<Button intent="danger" onclick={confirmDelete} data-testid="confirm-delete">
			Delete folder
		</Button>
	{/snippet}
</Dialog>

<style>
	.thumb {
		display: block;
		width: 48px;
		height: 48px;
		border-radius: 6px;
		background: #1c1f26;
		overflow: hidden;
	}
	.thumb img {
		width: 100%;
		height: 100%;
		object-fit: contain;
	}
	.layout {
		display: grid;
		grid-template-columns: minmax(18rem, 27rem) 1fr;
		gap: 1rem;
		align-items: start;
	}
	@media (max-width: 800px) {
		.layout {
			grid-template-columns: 1fr;
		}
	}
	.main {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		min-width: 0;
	}
	.head {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		width: 21rem;
		max-width: 100%;
	}
	.head > :global(:first-child) {
		flex: 1 1 auto;
		min-width: 0;
	}
	.head > :global(:last-child) {
		flex: none;
	}
	.tags {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.hint,
	.muted {
		opacity: 0.7;
		font-size: 0.85em;
	}
	.err {
		color: var(--tr-danger, #b00020);
	}
</style>
