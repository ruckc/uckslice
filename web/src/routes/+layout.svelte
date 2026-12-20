<script lang="ts">
	import '@ruckc/truss-ui/styles.css';
	import { AppShell, Button, NavList, Toaster } from '@ruckc/truss-ui';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { openRequests, poll, refreshOpenRequests } from '../lib/operator.svelte';
	import { canInstall, initInstallPrompt, onInstallChange, promptInstall } from '../lib/pwa';

	let { children } = $props();
	const path = $derived(page.url.pathname);
	let octoprints = $state<{ label: string; href: string }[]>([]);
	let installable = $state(false);
	onMount(() => {
		initInstallPrompt();
		installable = canInstall();
		return onInstallChange(() => (installable = canInstall()));
	});
	onMount(() => {
		void refreshOpenRequests();
		return poll(refreshOpenRequests);
	});
	onMount(async () => {
		try {
			const res = await fetch('/api/printers');
			if (!res.ok) return;
			const list = (await res.json()) as { name: string; public_path?: string | null }[];
			octoprints = list
				.filter((p) => p.public_path)
				.map((p) => ({ label: p.name, href: `${p.public_path}/` }));
		} catch {
			/* backend unreachable: no links */
		}
	});
	const octoItems = $derived(octoprints.map((o) => ({ ...o, current: false })));
	const items = $derived([
		{ label: 'Slice', href: '/', current: path === '/' },
		{ label: 'Jobs', href: '/jobs', current: path.startsWith('/jobs') },
		{ label: 'Profiles', href: '/profiles', current: path.startsWith('/profiles') },
		{
			label: openRequests.count ? `Printers (${openRequests.count})` : 'Printers',
			href: '/printers',
			current: path.startsWith('/printers')
		},
		{
			label: 'Notifications',
			href: '/settings/notifications',
			current: path.startsWith('/settings')
		}
	]);
</script>

<AppShell name="uckslice" currentPath={path} brandHref="/" persistPrefs={false}>
	{#snippet sidebar()}
		<NavList label="Main" orientation="vertical" {items} />
		{#if octoItems.length}
			<NavList label="OctoPrint" orientation="vertical" items={octoItems} />
		{/if}
		{#if installable}
			<Button size="sm" variant="minimal" onclick={promptInstall}>Install app</Button>
		{/if}
	{/snippet}
	{@render children()}
</AppShell>
<Toaster />
