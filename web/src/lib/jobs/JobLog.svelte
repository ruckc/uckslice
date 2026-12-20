<script lang="ts">
	import { LogView } from '@ruckc/truss-ui';
	import { jobsApi } from '../jobs';

	let { id, status }: { id: number; status: string } = $props();
	let text = $state('Loading...');

	$effect(() => {
		void status; // reload when the job changes state
		jobsApi
			.log(id)
			.then(
				(l) =>
					(text =
						[l.error && `ERROR: ${l.error}`, l.log].filter(Boolean).join('\n') || '(no log output)')
			)
			.catch((e) => (text = `Could not load log: ${e.message}`));
	});
</script>

<LogView {text} title="Slicer log" maxHeight="20rem" />
