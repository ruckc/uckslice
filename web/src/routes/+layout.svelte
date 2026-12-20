<script lang="ts">
	import '@ruckc/truss-ui/styles.css';
	import { AppShell, Button, NavList, Toaster } from '@ruckc/truss-ui';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { logout, me, type AuthUser } from '../lib/auth';
	import { openRequests, poll, refreshOpenRequests } from '../lib/operator.svelte';
	import { canInstall, initInstallPrompt, onInstallChange, promptInstall } from '../lib/pwa';

	let { children } = $props();
	const path = $derived(page.url.pathname);
	let octoprints = $state<{ label: string; href: string }[]>([]);
	let installable = $state(false);
	let user = $state<AuthUser | null>(null);
	onMount(async () => {
		user = await me(); // 401 -> installAuthFetch redirects to /auth/login
	});
	const shellUser = $derived(
		user
			? {
					name: user.name ?? user.email ?? user.sub,
					email: user.email ?? `${user.provider}:${user.sub}`,
					avatarUrl: user.picture
				}
			: null
	);
	const accountItems = [
		{ label: 'MCP tokens', href: '/settings/tokens' },
		{ label: 'Notifications', href: '/settings/notifications' }
	];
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
			const list = (await res.json()) as {
				name: string;
				public_path?: string | null;
				public_url?: string | null;
			}[];
			octoprints = list
				.filter((p) => p.public_url || p.public_path)
				.map((p) => ({ label: p.name, href: p.public_url ?? `${p.public_path}/` }));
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
		}
	]);
</script>

<AppShell
	name="uckslice"
	currentPath={path}
	brandHref="/"
	persistPrefs={false}
	user={shellUser}
	{accountItems}
	onsignout={logout}
	labels={{ signOut: 'Log out' }}
>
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
