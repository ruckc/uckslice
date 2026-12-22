<script lang="ts">
	import { page } from '$app/state';
	import ModelsBrowser from '../../../../lib/ModelsBrowser.svelte';
</script>

<ModelsBrowser view={Number(page.params.fid)} />
