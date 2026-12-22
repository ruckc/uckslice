<script lang="ts">
	import {
		Badge,
		Button,
		DataTable,
		EmptyState,
		FileUpload,
		Input,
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
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { catalogApi, fmtBytes, fmtTime, type FolderNode, type Model } from '../../lib/catalog';

	type Row = Model & { key: string; folder: string; tagList: string; result: string };

	let folders = $state<FolderNode[]>([]);
	let counts = $state({ unfiled: 0, total: 0 });
	let tags = $state<{ tag: string; models: number }[]>([]);
	let models = $state<Model[]>([]);
	const initial = page.url.searchParams.get('folder');
	let selected = $state(initial ? `f:${initial}` : 'all'); // 'all' | 'unfiled' | `f:<id>`
	let expanded = $state<string[]>([]);
	let activeTags = $state<string[]>([]);
	let query = $state('');
	let newFolder = $state('');
	let error = $state('');
	let loaded = $state(false);

	const folderId = $derived(selected.startsWith('f:') ? Number(selected.slice(2)) : null);
	const flatten = (ns: FolderNode[]): FolderNode[] =>
		ns.flatMap((n) => [n, ...flatten(n.children)]);
	const byId = $derived<Record<number, FolderNode>>(
		Object.fromEntries(flatten(folders).map((f) => [f.id, f]))
	);
	const toNode = (f: FolderNode): TreeNode => ({
		id: `f:${f.id}`,
		label: f.name,
		badge: f.models || undefined,
		data: f,
		children: f.children.map(toNode)
	});
	const nodes = $derived<TreeNode[]>([
		{ id: 'all', label: 'All models', badge: counts.total },
		{ id: 'unfiled', label: 'Unfiled', badge: counts.unfiled },
		...folders.map(toNode)
	]);
	const title = $derived(
		selected === 'all'
			? 'All models'
			: selected === 'unfiled'
				? 'Unfiled'
				: (byId[folderId ?? -1]?.name ?? 'Folder')
	);

	async function loadTree() {
		const [f, t] = await Promise.all([catalogApi.folders(), catalogApi.tags()]);
		folders = f.folders;
		counts = { unfiled: f.unfiled, total: f.total };
		tags = t;
		activeTags = activeTags.filter((a) => t.some((x) => x.tag === a));
	}
	async function loadModels() {
		try {
			models = await catalogApi.models({
				folderId,
				recursive: true,
				unfiled: selected === 'unfiled',
				tags: activeTags,
				q: query || undefined
			});
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
		loaded = true;
	}
	const refresh = () => Promise.all([loadTree(), loadModels()]).catch((e) => (error = String(e)));
	onMount(() => void refresh());
	$effect(() => {
		void selected;
		void activeTags.length;
		void loadModels();
	});

	async function run(fn: () => Promise<unknown>, ok?: string) {
		try {
			await fn();
			if (ok) toasts.success(ok);
			await refresh();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}
	function createFolder() {
		const name = newFolder.trim();
		if (!name) return;
		void run(async () => {
			const f = await catalogApi.createFolder(name, folderId);
			newFolder = '';
			if (folderId != null) expanded = [...new Set([...expanded, `f:${folderId}`])];
			selected = `f:${f.id}`;
		}, `Folder “${name}” created`);
	}
	function folderMenu(node: TreeNode): MenuEntry[] {
		const f = node.data as FolderNode | undefined;
		if (!f) return [];
		return [
			{
				label: 'Rename…',
				onselect: () => {
					const name = prompt('Folder name', f.name)?.trim();
					if (name && name !== f.name) void run(() => catalogApi.renameFolder(f.id, name));
				}
			},
			{
				label: 'Move to top level',
				disabled: f.parent_id === null,
				onselect: () => void run(() => catalogApi.moveFolder(f.id, null))
			},
			{ divider: true },
			{
				label: 'Delete',
				danger: true,
				disabled: f.models > 0 || f.children.length > 0,
				tooltip: f.models || f.children.length ? 'Only empty folders can be deleted' : undefined,
				onselect: () =>
					void run(async () => {
						await catalogApi.deleteFolder(f.id);
						if (selected === node.id) selected = 'all';
					}, `Folder “${f.name}” deleted`)
			}
		];
	}
	const isFolder = (n: TreeNode) => n.id.startsWith('f:');
	function dropFolder(
		sources: TreeNode[],
		target: TreeNode,
		position: 'before' | 'after' | 'inside'
	) {
		const t = target.data as FolderNode;
		const parent = position === 'inside' ? t.id : t.parent_id;
		for (const s of sources)
			void run(() => catalogApi.moveFolder((s.data as FolderNode).id, parent));
	}

	async function onfiles(files: File[]) {
		for (const f of files) {
			await run(async () => {
				const m = await catalogApi.upload(f, folderId);
				toasts.success(
					m.created ? `Added ${m.name}` : `${f.name} is already in the catalog as “${m.name}”`
				);
			});
		}
	}

	const rows = $derived<Row[]>(
		models.map((m) => ({
			...m,
			key: String(m.id),
			folder: m.folder_path.map((f) => f.name).join(' / ') || '—',
			tagList: m.tags.join(', '),
			result: `${m.stats.successes}/${m.stats.failures}`
		}))
	);
	const columns: Column<Row>[] = [
		{ key: 'name', header: 'Model', sortable: true, flex: 3 },
		{ key: 'folder', header: 'Folder', sortable: true, flex: 2 },
		{ key: 'tagList', header: 'Tags', flex: 2 },
		{ key: 'versions', header: 'G-code', sortable: true, width: 90 },
		{ key: 'size_bytes', header: 'Size', sortable: true, width: 90 },
		{ key: 'result', header: 'Prints ✓/✗', width: 130 },
		{ key: 'updated_at', header: 'Updated', sortable: true, width: 170 }
	];
</script>

<Page
	title="Models"
	subtitle="Your catalog: every model, its G-code versions and how its prints went"
>
	{#if error}<p class="err" role="alert">{error}</p>{/if}
	<div class="layout">
		<Panel title="Folders">
			<Tree
				label="Folders"
				{nodes}
				bind:selected
				bind:expanded
				nodeMenu={folderMenu}
				draggable
				canDrop={(sources, target) => sources.every(isFolder) && isFolder(target)}
				ondrop={dropFolder}
			/>
			<form
				class="new-folder"
				onsubmit={(e) => {
					e.preventDefault();
					createFolder();
				}}
			>
				<Input
					label={folderId != null ? `New folder in “${title}”` : 'New folder'}
					bind:value={newFolder}
					placeholder="Folder name"
				/>
				<Button type="submit" size="sm" disabled={!newFolder.trim()}>Add</Button>
			</form>
			<p class="hint">Drag folders to nest them; right-click for rename, move and delete.</p>
		</Panel>

		<div class="main">
			<div class="filters">
				<SearchField
					label="Search"
					placeholder="Name, file, notes or tag"
					bind:value={query}
					debounce={250}
					onsearch={() => void loadModels()}
					onclear={() => void loadModels()}
				/>
				{#if tags.length}
					<div class="tags" role="group" aria-label="Filter by tag">
						{#each tags as t (t.tag)}
							<ToggleChip
								size="sm"
								check
								pressed={activeTags.includes(t.tag)}
								onchange={(on) =>
									(activeTags = on
										? [...activeTags, t.tag]
										: activeTags.filter((x) => x !== t.tag))}
							>
								{t.tag} ({t.models})
							</ToggleChip>
						{/each}
					</div>
				{/if}
			</div>
			<FileUpload
				label={`Add models to “${selected === 'all' ? 'Unfiled' : title}”`}
				hint="STL, 3MF, OBJ, STEP or AMF; the same file twice is kept once"
				accept=".stl,.3mf,.obj,.step,.stp,.amf"
				multiple
				list={false}
				{onfiles}
			/>
			{#if loaded && rows.length === 0}
				<EmptyState
					title={query || activeTags.length ? 'No models match' : 'No models here yet'}
					description="Upload a model above, or slice one: every sliced model lands in the catalog."
				/>
			{:else}
				<DataTable caption={title} {columns} {rows} rowKey={(r) => r.key} width="fill">
					{#snippet cell(row, column, text)}
						{#if column.key === 'name'}
							<a href={`/models/${row.id}`}>{row.name}</a>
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
						{:else}
							{text}
						{/if}
					{/snippet}
				</DataTable>
			{/if}
		</div>
	</div>
</Page>

<style>
	.layout {
		display: grid;
		grid-template-columns: minmax(14rem, 18rem) 1fr;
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
	.filters {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	.tags {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.new-folder {
		display: flex;
		align-items: end;
		gap: 0.5rem;
		margin-top: 0.75rem;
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
