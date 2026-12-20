<script lang="ts">
	import '@ruckc/truss-ui/styles.css';
	import { AppShell, NavList, Toaster } from '@ruckc/truss-ui';
	import { page } from '$app/state';

	let { children } = $props();
	const path = $derived(page.url.pathname);
	const items = $derived([
		{ label: 'Slice', href: '/', current: path === '/' },
		{ label: 'Jobs', href: '/jobs', current: path.startsWith('/jobs') },
		{ label: 'Profiles', href: '/profiles', current: path.startsWith('/profiles') }
	]);
</script>

<AppShell name="uckslice" currentPath={path} brandHref="/" persistPrefs={false}>
	{#snippet sidebar()}
		<NavList label="Main" orientation="vertical" {items} />
	{/snippet}
	{@render children()}
</AppShell>
<Toaster />
