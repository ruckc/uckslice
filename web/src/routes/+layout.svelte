<script lang="ts">
	import '@ruckc/truss-ui/styles.css';
	import { AppShell, NavList, Toaster } from '@ruckc/truss-ui';
	import { page } from '$app/state';
	import { onMount } from 'svelte';
	import { logout, me, type AuthUser } from '../lib/auth';
	import { openRequests, poll, refreshOpenRequests } from '../lib/operator.svelte';
	import { canInstall, initInstallPrompt, onInstallChange, promptInstall } from '../lib/pwa';

	let { children } = $props();
	const path = $derived(page.url.pathname);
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
		{ label: 'MCP', href: '/settings/mcp', icon: 'key' },
		{ label: 'Notifications', href: '/settings/notifications', icon: 'bell' }
	];
	// "Install app" lives in the account (avatar) menu; AppShell shows it while the browser offers installing
	const installPrompt = {
		get canInstall() {
			return installable;
		},
		install: promptInstall
	};
	onMount(() => {
		initInstallPrompt();
		installable = canInstall();
		return onInstallChange(() => (installable = canInstall()));
	});
	onMount(() => {
		void refreshOpenRequests();
		return poll(refreshOpenRequests);
	});
	const items = $derived([
		{ label: 'Dashboard', href: '/', icon: 'home', current: path === '/' },
		{ label: 'Models', href: '/models', icon: 'layers', current: path.startsWith('/models') },
		{
			label: 'Queue',
			href: '/queue',
			icon: 'list',
			current: path.startsWith('/queue') || path.startsWith('/jobs')
		},
		{ label: 'Profiles', href: '/profiles', icon: 'cog', current: path.startsWith('/profiles') },
		{
			label: openRequests.count ? `Printers (${openRequests.count})` : 'Printers',
			href: '/printers',
			icon: 'print',
			current: path.startsWith('/printers')
		},
		{
			label: 'Calibrate',
			href: '/calibrate',
			icon: 'chart',
			current: path.startsWith('/calibrate')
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
	{installPrompt}
	onsignout={logout}
	labels={{ signOut: 'Log out' }}
	navToggle="always"
	peekOnHover
>
	{#snippet sidebar({ collapsed, peeking })}
		<!-- the app drawer: a drawer on phones, a docked list or (collapsed) an icon rail above -->
		<div class="side">
			<NavList
				label="Main"
				orientation="vertical"
				{items}
				collapseLabelBelow={collapsed && !peeking ? 100000 : undefined}
			/>
		</div>
	{/snippet}
	{@render children()}
</AppShell>
<Toaster />

<style>
	.side {
		padding: 0.5rem;
	}
</style>
