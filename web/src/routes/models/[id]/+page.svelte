<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import {
		Alert,
		Badge,
		Breadcrumbs,
		Button,
		Callout,
		ConfirmPopover,
		DataTable,
		EditableText,
		Panel,
		Page,
		Select,
		TagInput,
		Textarea,
		toasts,
		type Column
	} from '@ruckc/truss-ui';
	import {
		catalogApi,
		fmtBytes,
		fmtTime,
		folderOptions,
		printResult,
		type FolderNode,
		type ModelDetail,
		type Print,
		type Verdict,
		type Version
	} from '../../../lib/catalog';
	import { pickable } from '../../../lib/benchmarks';
	import PlateView from '../../../lib/plate/PlateView.svelte';
	import type { Bed } from '../../../lib/plate/scene';

	const id = $derived(page.params.id ?? '');
	let m = $state<ModelDetail | null>(null);
	let folders = $state<FolderNode[]>([]);
	let allTags = $state<string[]>([]);
	let printers = $state<{ id: string; name: string; bed?: Bed }[]>([]);
	// 3D preview: the model's file on a printer's bed
	let previewFile = $state<File | null>(null);
	let previewError = $state('');
	let previewPrinter = $state<string | null>(null);
	const previewBed = $derived(
		printers.find((p) => p.id === previewPrinter)?.bed ?? printers[0]?.bed ?? null
	);
	const locked = $derived(!!m?.benchmark);
	let error = $state('');
	let notes = $state('');
	// manual print log form
	let logPrinter = $state<string | null>(null);
	let logOutcome = $state<'completed' | 'failed' | 'cancelled' | null>('completed');
	let logVerdict = $state<Verdict | 'none' | null>('none');
	let logVersion = $state<number | null>(0);
	let logNotes = $state('');

	async function load() {
		try {
			m = await catalogApi.model(id);
			notes = m.notes ?? '';
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}
	$effect(() => {
		void id;
		void load();
		catalogApi
			.folders()
			.then((f) => (folders = f.folders))
			.catch(() => {});
		catalogApi
			.tags()
			.then((t) => (allTags = t.map((x) => x.tag)))
			.catch(() => {});
		fetch('/api/printers')
			.then((r) => (r.ok ? r.json() : []))
			.then((p) => {
				printers = p;
				logPrinter ??= p[0]?.id ?? null;
				previewPrinter ??= p[0]?.id ?? null;
			})
			.catch(() => {});
	});
	$effect(() => {
		const cur = m;
		if (!cur || cur.kind !== 'mesh') return; // designs show as an image
		const key = `${cur.id}:${cur.sha256}`;
		if (previewFile && previewKey === key) return;
		previewKey = key;
		previewError = '';
		catalogApi
			.mesh(cur)
			.then((f) => (previewFile = f))
			.catch((e) => {
				previewFile = null;
				previewError = e instanceof Error ? e.message : String(e);
			});
	});
	let previewKey = '';

	// refresh while something is printing (the outcome arrives from uckprint)
	$effect(() => {
		if (!m?.prints.some((p) => p.outcome === 'printing')) return;
		const t = setInterval(load, 10_000);
		return () => clearInterval(t);
	});

	async function save(fields: Parameters<typeof catalogApi.update>[1], ok?: string) {
		if (!m) return;
		try {
			await catalogApi.update(m.id, fields);
			if (ok) toasts.success(ok);
			await load();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}
	async function judge(p: Print, fields: Parameters<typeof catalogApi.judge>[1]) {
		try {
			await catalogApi.judge(p.id, fields);
			await load();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}
	async function logPrint(e: SubmitEvent) {
		e.preventDefault();
		if (!m || !logPrinter || !logOutcome) return;
		try {
			await catalogApi.logPrint(m.id, {
				printer: logPrinter,
				outcome: logOutcome,
				verdict: logVerdict === 'none' ? null : logVerdict,
				notes: logNotes || undefined,
				job_id: logVersion || null
			});
			logNotes = '';
			toasts.success('Print logged');
			await load();
		} catch (err) {
			toasts.danger(err instanceof Error ? err.message : String(err));
		}
	}
	async function removeModel() {
		if (!m) return;
		try {
			await catalogApi.remove(m.id);
			toasts.success(`${m.name} deleted`);
			await goto('/models');
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}

	const printerName = (pid: string) => printers.find((p) => p.id === pid)?.name ?? pid;
	const short = (h: string | null) => (h ? h.slice(0, 8) : '–');
	const crumbs = $derived([
		{ label: 'Models', href: '/models' },
		...(m?.folder_path ?? []).map((f) => ({ label: f.name, href: `/models/folders/${f.id}` })),
		{ label: m?.name ?? id, href: `/models/${id}` }
	]);
	const folderChoices = $derived([{ value: 0, label: 'Unfiled' }, ...folderOptions(folders)]);

	type VRow = Version & { key: string; settings: string; result: string; options: string };
	const vrows = $derived<VRow[]>(
		(m?.gcode_versions ?? []).map((v) => ({
			...v,
			key: String(v.job_id),
			settings: short(v.settings_sha256),
			result: `${v.stats.successes}/${v.stats.failures}`,
			options: `${printerName(v.printer)} · ${v.nozzle} mm · ${v.filament.toUpperCase()}`
		}))
	);
	const vcols: Column<VRow>[] = [
		{ key: 'job_id', header: 'Job', width: 70 },
		{ key: 'created_at', header: 'Sliced', width: 170 },
		{ key: 'options', header: 'Printer · nozzle · filament', width: 280, flex: 3 },
		{ key: 'slicer_version', header: 'Slicer', width: 170, flex: 1 },
		{ key: 'settings', header: 'Settings', width: 110 },
		{ key: 'result', header: 'Prints ✓/✗', width: 120 },
		{ key: 'status', header: 'G-code', width: 110 }
	];
	/** sections a print can be judged by: from its version's calibration run */
	const sectionsOf = (jobId: number | null) =>
		pickable(m?.gcode_versions.find((v) => v.job_id === jobId)?.benchmark);
	const hasPicks = $derived((m?.prints ?? []).some((p) => sectionsOf(p.job_id).length > 0));
	type PRow = Print & { key: string; when: string };
	const prows = $derived<PRow[]>(
		(m?.prints ?? []).map((p) => ({
			...p,
			key: String(p.id),
			when: fmtTime(p.started_at ?? p.created_at)
		}))
	);
	const pcols = $derived<Column<PRow>[]>([
		{ key: 'when', header: 'Printed', width: 170 },
		{ key: 'printer', header: 'Printer', width: 240, flex: 1 },
		{ key: 'job_id', header: 'Version', width: 90 },
		{ key: 'outcome', header: 'Result', width: 200, flex: 1 },
		{ key: 'verdict', header: 'Your verdict', width: 230 },
		...(hasPicks ? [{ key: 'pick' as const, header: 'Best', width: 170 }] : []),
		{ key: 'notes', header: 'Notes', width: 240, flex: 3 }
	]);
	const versionChoices = $derived([
		{ value: 0, label: 'Unknown / not sliced here' },
		...(m?.gcode_versions ?? []).map((v) => ({
			value: v.job_id,
			label: `Job ${v.job_id}: ${printerName(v.printer)}, ${v.filament.toUpperCase()}`
		}))
	]);
</script>

<Page title={m?.name ?? `Model ${id}`} subtitle="Catalog model">
	{#if error}<Alert intent="danger" title="Error">{error}</Alert>{/if}
	{#if m}
		<Breadcrumbs items={crumbs} />
		<div class="top">
			<Panel title="Model">
				<div class="fields">
					{#if locked}
						<p class="muted">
							A calibration model generated by uckslice: it can't be renamed, moved, tagged or
							deleted. Slicing it runs the benchmark for the printer you pick.
						</p>
						<div class="tags">
							{#each m.tags as tag (tag)}<Badge>{tag}</Badge>{/each}
						</div>
						{#if m.notes}<p>{m.notes}</p>{/if}
					{:else}
						<EditableText
							label="Name"
							value={m.name}
							onconfirm={(v) => v.trim() && v !== m?.name && save({ name: v.trim() }, 'Renamed')}
						/>
						<Select
							label="Folder"
							options={folderChoices}
							value={m.folder_id ?? 0}
							onchange={(v: number | null) =>
								save({ folder_id: v ? v : null }, v ? 'Moved' : 'Moved to Unfiled')}
						/>
						<TagInput
							label="Tags"
							value={m.tags}
							suggestions={allTags}
							onchange={(tags) => save({ tags })}
						/>
						<Textarea
							label="Notes"
							bind:value={notes}
							autosize
							rows={3}
							onblur={() => notes !== (m?.notes ?? '') && save({ notes }, 'Notes saved')}
						/>
					{/if}
				</div>
				<p class="muted">
					{m.filename} · {fmtBytes(m.size_bytes)} · sha256 {short(m.sha256)} · added {fmtTime(
						m.created_at
					)}{m.created_by ? ` by ${m.created_by}` : ''}
				</p>
				<div class="actions">
					{#if m.kind === 'mesh'}
						<Button intent="primary" href={`/models/${m.id}/slice`}>Slice this model</Button>
					{:else}
						<Button intent="primary" href={`/models/${m.id}/laser`}>Make a laser job</Button>
					{/if}
					<Button variant="tonal" href={catalogApi.fileUrl(m.id)} download={m.filename}>
						Download
					</Button>
					{#if !locked}
						<ConfirmPopover
							message={`Delete ${m.name}, its file and its print log? Its slice jobs stay.`}
							confirmLabel="Delete"
							intent="danger"
							onconfirm={removeModel}
						>
							{#snippet trigger(props)}
								<Button variant="minimal" intent="danger" {...props}>Delete</Button>
							{/snippet}
						</ConfirmPopover>
					{/if}
				</div>
			</Panel>
			<Panel title="Track record">
				<div class="stats">
					<div><strong>{m.stats.prints}</strong><span>prints</span></div>
					<div class="ok"><strong>{m.stats.successes}</strong><span>succeeded</span></div>
					<div class="bad"><strong>{m.stats.failures}</strong><span>failed</span></div>
					<div><strong>{m.stats.unjudged}</strong><span>not judged</span></div>
				</div>
				<p class="muted">Last printed: {fmtTime(m.stats.last_printed)}</p>
			</Panel>
		</div>

		<Panel title="Preview">
			{#snippet actions()}
				{#if printers.length > 1 && m?.kind === 'mesh'}
					<Select
						aria-label="Show on the bed of"
						options={printers.map((p) => ({ value: p.id, label: p.name }))}
						value={previewPrinter}
						onchange={(v: string | null) => (previewPrinter = v)}
					/>
				{/if}
			{/snippet}
			{#if m.kind === 'mesh'}
				{#if previewError}
					<Callout intent="danger" title="Could not show the model">{previewError}</Callout>
				{:else if !previewFile}
					<p class="muted">Loading the model…</p>
				{/if}
				<PlateView file={previewFile} bed={previewBed} fixed />
			{:else}
				<div class="design">
					<img src={catalogApi.fileUrl(m.id)} alt={`Design ${m.name}`} />
				</div>
			{/if}
		</Panel>

		<Panel
			title={`G-code versions (${vrows.length})`}
			subtitle="Every slice of this model, with the slicer and exact settings it was made with. Versions with the same settings hash were sliced identically."
		>
			{#if vrows.length === 0}
				<p class="muted">Not sliced yet.</p>
			{:else}
				<DataTable
					caption="G-code versions"
					columns={vcols}
					rows={vrows}
					rowKey={(r) => r.key}
					width="fill"
					detailMode="expand"
				>
					{#snippet cell(row, column, text)}
						{#if column.key === 'job_id'}
							<a href={`/jobs/${row.job_id}`}>{row.job_id}</a>
						{:else if column.key === 'created_at'}
							{fmtTime(row.created_at)}
						{:else if column.key === 'options'}
							{text}
							{#if row.brick_layers}<Badge intent="primary">brick</Badge>{/if}
						{:else if column.key === 'slicer_version'}
							{row.slicer_version ?? '–'}
						{:else if column.key === 'settings'}
							{#if row.settings_sha256}
								<a href={`/api/jobs/${row.job_id}/settings`} title={row.settings_sha256}>{text}</a>
							{:else}–{/if}
						{:else if column.key === 'result'}
							{#if row.stats.prints === 0}<span class="muted">none</span>{:else}
								<Badge intent="success">✓ {row.stats.successes}</Badge>
								<Badge intent="danger">✗ {row.stats.failures}</Badge>
							{/if}
						{:else if column.key === 'status'}
							{#if row.status === 'done'}
								<a href={`/api/jobs/${row.job_id}/gcode`}>download</a>
							{:else}
								<Badge intent={row.status === 'failed' ? 'danger' : 'primary'}>{row.status}</Badge>
							{/if}
						{:else}
							{text}
						{/if}
					{/snippet}
					{#snippet detail(row)}
						<dl class="facts">
							<dt>Profile</dt>
							<dd>
								{row.derived_profile
									? `derived profile “${row.derived_profile}”`
									: 'base profile'}{row.brick_layers ? ', brick layers' : ''}
							</dd>
							<dt>Overrides</dt>
							<dd>
								{Object.entries(row.overrides)
									.map(([k, val]) => `${k} = ${JSON.stringify(val)}`)
									.join(', ') || 'none'}
							</dd>
							<dt>Settings</dt>
							<dd>
								{#if row.settings_sha256}<a href={`/api/jobs/${row.job_id}/settings`}>
										settings.json
									</a>
									<code>{row.settings_sha256}</code>{:else}not recorded (sliced before the catalog){/if}
							</dd>
							<dt>Slicer</dt>
							<dd>{row.slicer_version ?? 'unknown'} <code>{row.engine_image ?? ''}</code></dd>
							<dt>G-code</dt>
							<dd>
								{[
									row.gcode.estimated_time,
									row.gcode.filament_used_g && `${row.gcode.filament_used_g} g`,
									row.gcode.layer_count && `${row.gcode.layer_count} layers`,
									row.gcode.size_bytes && fmtBytes(row.gcode.size_bytes)
								]
									.filter(Boolean)
									.join(' · ') || '–'}
								<code>{row.gcode_sha256 ?? ''}</code>
							</dd>
						</dl>
					{/snippet}
				</DataTable>
			{/if}
		</Panel>

		<Panel
			title={`Prints (${prows.length})`}
			subtitle="Logged automatically when uckprint prints a version; you judge how it turned out."
		>
			{#if prows.length === 0}
				<p class="muted">No prints logged yet.</p>
			{:else}
				<DataTable caption="Prints" columns={pcols} rows={prows} rowKey={(r) => r.key} width="fill">
					{#snippet cell(row, column, text)}
						{#if column.key === 'printer'}
							{printerName(row.printer)}
							{#if row.source === 'manual'}<Badge intent="neutral">manual</Badge>{/if}
						{:else if column.key === 'job_id'}
							{#if row.job_id}<a href={`/jobs/${row.job_id}`}>{row.job_id}</a>{:else}–{/if}
						{:else if column.key === 'outcome'}
							<Badge intent={printResult(row).intent}>{row.outcome}</Badge>
							{#if row.end_reason}<small class="muted">{row.end_reason}</small>{/if}
						{:else if column.key === 'verdict'}
							<div class="verdict" role="group" aria-label="Verdict">
								<Button
									size="sm"
									variant={row.verdict === 'success' ? 'filled' : 'minimal'}
									intent="success"
									aria-pressed={row.verdict === 'success'}
									disabled={row.outcome === 'printing'}
									onclick={() =>
										judge(row, { verdict: row.verdict === 'success' ? null : 'success' })}
								>
									✓ Success
								</Button>
								<Button
									size="sm"
									variant={row.verdict === 'failure' ? 'filled' : 'minimal'}
									intent="danger"
									aria-pressed={row.verdict === 'failure'}
									disabled={row.outcome === 'printing'}
									onclick={() =>
										judge(row, { verdict: row.verdict === 'failure' ? null : 'failure' })}
								>
									✗ Failure
								</Button>
							</div>
						{:else if column.key === 'pick'}
							{#if sectionsOf(row.job_id).length}
								<Select
									ariaLabel="Best section"
									placeholder="Pick the best"
									disabled={row.outcome === 'printing'}
									options={sectionsOf(row.job_id).map((s) => ({
										value: s.value as number,
										label: s.label
									}))}
									value={row.pick}
									onchange={(v: number | null) => v !== row.pick && judge(row, { pick: v })}
								/>
							{:else}–{/if}
						{:else if column.key === 'notes'}
							<EditableText
								label="Notes"
								value={row.notes ?? ''}
								placeholder="What happened?"
								onconfirm={(v) => v !== (row.notes ?? '') && judge(row, { notes: v })}
							/>
						{:else}
							{text}
						{/if}
					{/snippet}
				</DataTable>
			{/if}
			<form class="log" onsubmit={logPrint}>
				<h3>Log a print made elsewhere</h3>
				<div class="log-fields">
					<Select
						label="Printer"
						options={printers.map((p) => ({ value: p.id, label: p.name }))}
						bind:value={logPrinter}
					/>
					<Select label="G-code version" options={versionChoices} bind:value={logVersion} />
					<Select
						label="Outcome"
						options={[
							{ value: 'completed', label: 'Completed' },
							{ value: 'failed', label: 'Failed' },
							{ value: 'cancelled', label: 'Cancelled' }
						]}
						bind:value={logOutcome}
					/>
					<Select
						label="Verdict"
						options={[
							{ value: 'none', label: 'Not judged' },
							{ value: 'success', label: 'Success' },
							{ value: 'failure', label: 'Failure' }
						]}
						bind:value={logVerdict}
					/>
				</div>
				<Textarea label="Notes" bind:value={logNotes} rows={2} />
				<div><Button type="submit" disabled={!logPrinter || !logOutcome}>Log print</Button></div>
			</form>
		</Panel>
	{/if}
</Page>

<style>
	.facts {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.25rem 1rem;
		margin: 0.5rem 0;
		font-size: 0.9em;
	}
	.facts dt {
		opacity: 0.7;
	}
	.facts dd {
		margin: 0;
		overflow-wrap: anywhere;
	}
	.facts code {
		font-size: 0.85em;
		opacity: 0.8;
	}
	.top {
		display: grid;
		grid-template-columns: 2fr 1fr;
		gap: 1rem;
		margin: 1rem 0;
		align-items: start;
	}
	@media (max-width: 900px) {
		.top {
			grid-template-columns: 1fr;
		}
	}
	.design {
		display: grid;
		place-items: center;
		min-height: 16rem;
		padding: 1rem;
		border-radius: 0.5rem;
		background: repeating-conic-gradient(#e8ebf0 0% 25%, #ffffff 0% 50%) 0 0 / 20px 20px;
	}
	.design img {
		max-width: 100%;
		max-height: 28rem;
	}
	.tags {
		display: flex;
		flex-wrap: wrap;
		gap: 0.375rem;
	}
	.fields,
	.log {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	.log {
		margin-top: 1rem;
	}
	.log h3 {
		margin: 0;
		font-size: 0.95rem;
	}
	.log-fields {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
		gap: 0.75rem;
	}
	.actions,
	.verdict {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		margin-top: 0.75rem;
	}
	.verdict {
		margin-top: 0;
	}
	.stats {
		display: grid;
		grid-template-columns: repeat(4, 1fr);
		gap: 0.5rem;
		text-align: center;
	}
	.stats strong {
		display: block;
		font-size: 1.6rem;
	}
	.stats span {
		font-size: 0.8rem;
		opacity: 0.75;
	}
	.ok strong {
		color: var(--tr-success, #15803d);
	}
	.bad strong {
		color: var(--tr-danger, #b00020);
	}
	.muted {
		opacity: 0.7;
		font-size: 0.85em;
	}
	small.muted {
		display: block;
	}
	:global(.tr-panel) + :global(.tr-panel) {
		margin-top: 1rem;
	}
</style>
