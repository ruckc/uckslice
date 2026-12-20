<script lang="ts">
	import { Badge, DataTable, Page, type Column } from '@ruckc/truss-ui';
	import JobActions from '../../lib/jobs/JobActions.svelte';
	import JobLog from '../../lib/jobs/JobLog.svelte';
	import { isActive, jobsApi, type ApiJob } from '../../lib/jobs';

	type Row = ApiJob & { key: string };

	let jobs = $state<ApiJob[]>([]);
	let printers = $state<{ id: string; name: string }[]>([]);
	let error = $state('');
	const rows = $derived<Row[]>(jobs.map((j) => ({ ...j, key: String(j.id) })));
	const active = $derived(jobs.some(isActive));
	const printerName = (id: string) => printers.find((p) => p.id === id)?.name ?? id;

	async function refresh() {
		try {
			jobs = await jobsApi.list();
			error = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}

	$effect(() => {
		refresh();
		jobsApi
			.printers()
			.then((p) => (printers = p))
			.catch(() => {});
	});

	// Poll only while something is queued or slicing.
	$effect(() => {
		if (!active) return;
		const t = setInterval(refresh, 2000);
		return () => clearInterval(t);
	});

	const intent = {
		queued: 'neutral',
		slicing: 'primary',
		done: 'success',
		failed: 'danger'
	} as const;
	const columns: Column<Row>[] = [
		{ key: 'id', header: 'ID', width: 70 },
		{ key: 'model_name', header: 'Model', sortable: true, flex: 2 },
		{ key: 'printer', header: 'Printer', sortable: true },
		{ key: 'nozzle', header: 'Nozzle' },
		{ key: 'filament', header: 'Filament', sortable: true },
		{ key: 'status', header: 'Status', sortable: true },
		{ key: 'created_at', header: 'Created', sortable: true, flex: 1 },
		{ key: 'key', header: 'Actions', flex: 3 }
	];
</script>

<Page title="Jobs" subtitle={active ? 'Queue and history (updating)' : 'Queue and history'}>
	{#if error}<p role="alert">Could not load jobs: {error}</p>{/if}
	<DataTable caption="Jobs" {columns} {rows} rowKey={(r) => r.key} detailMode="expand">
		{#snippet cell(row, column, text)}
			{#if column.key === 'status'}
				<Badge intent={intent[row.status]}>
					{row.status}{row.sent ? ', sent' : ''}
				</Badge>
			{:else if column.key === 'printer'}
				{printerName(row.printer)}
			{:else if column.key === 'key'}
				<JobActions job={row} {printers} onchange={refresh} ondeleted={refresh} />
			{:else}
				{text}
			{/if}
		{/snippet}
		{#snippet detail(row)}
			<JobLog id={row.id} status={row.status} />
		{/snippet}
	</DataTable>
</Page>
