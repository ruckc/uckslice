<script lang="ts">
	import { DataTable, Page, type Column } from '@ruckc/truss-ui';
	import { api, type Job } from '../../lib/api';

	let jobs = $state<Job[]>([]);
	$effect(() => {
		api.jobs().then((r) => (jobs = r.data));
	});
	const columns: Column<Job>[] = [
		{ key: 'id', header: 'ID', width: 70 },
		{ key: 'model', header: 'Model', sortable: true, flex: 2 },
		{ key: 'printer', header: 'Printer', sortable: true },
		{ key: 'nozzle', header: 'Nozzle', type: 'number' as const },
		{ key: 'filament', header: 'Filament', sortable: true },
		{ key: 'status', header: 'Status', sortable: true },
		{ key: 'createdAt', header: 'Created', sortable: true, flex: 1 }
	];
</script>

<Page title="Jobs" subtitle="Queue and history">
	<DataTable caption="Jobs" {columns} rows={jobs} rowKey={(r) => r.id} />
</Page>
