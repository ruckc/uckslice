<script lang="ts">
	import { DataTable, Page, type Column } from '@ruckc/truss-ui';
	import { api, type Profile } from '../../lib/api';

	let profiles = $state<Profile[]>([]);
	$effect(() => {
		api.profiles().then((r) => (profiles = r.data));
	});
	const columns: Column<Profile>[] = [
		{ key: 'name', header: 'Name', sortable: true, flex: 2 },
		{ key: 'printer', header: 'Printer', sortable: true },
		{ key: 'nozzle', header: 'Nozzle', type: 'number' as const },
		{ key: 'filament', header: 'Filament', sortable: true },
		{ key: 'layerHeight', header: 'Layer height', type: 'number' as const }
	];
</script>

<Page title="Profiles" subtitle="Slicing profiles">
	<DataTable caption="Profiles" {columns} rows={profiles} rowKey={(r) => r.id} />
</Page>
