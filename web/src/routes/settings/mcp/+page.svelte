<script lang="ts">
	import { Badge, Button, Callout, Page, toasts } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';

	type App = {
		id: string;
		client_id: string;
		client_name: string;
		scopes: string[];
		connected_at: string;
		last_used_at: string;
		active: boolean;
	};
	const SCOPE_HINTS: Record<string, string> = {
		'uckslice.read': 'see jobs, models, previews and printer status',
		'uckslice.slice': 'upload models, slice and send jobs to a printer (held)',
		'uckslice.print': 'start prints and ask for operator actions'
	};

	let url = $state('');
	let apps = $state<App[]>([]);
	let loaded = $state(false);

	async function load() {
		const [s, c] = await Promise.all([fetch('/api/mcp/server'), fetch('/api/mcp/clients')]);
		if (s.ok) url = (await s.json()).url;
		if (c.ok) apps = await c.json();
		loaded = true;
	}
	onMount(load);

	async function copy(text: string) {
		await navigator.clipboard.writeText(text);
		toasts.success('Copied');
	}
	async function disconnect(a: App) {
		const r = await fetch(`/api/mcp/clients/${a.id}`, { method: 'DELETE' });
		if (r.ok) toasts.success(`Disconnected ${a.client_name}`);
		else toasts.danger(`Could not disconnect (HTTP ${r.status})`);
		await load();
	}
	const when = (s: string) => new Date(s).toLocaleString();
	const claudeCode = $derived(`claude mcp add --transport http uckslice ${url}`);
</script>

<Page
	title="MCP"
	subtitle="Connect AI assistants to uckslice. They sign in with your account (OAuth)."
>
	<section aria-label="Connect">
		<h2>Connect an app</h2>
		<p>Add this server URL as a remote MCP server (custom connector) in your app:</p>
		<p class="copy">
			<code data-testid="mcp-url">{url}</code>
			<Button size="sm" variant="minimal" onclick={() => copy(url)} disabled={!url}>Copy</Button>
		</p>
		<p>Claude Code:</p>
		<p class="copy">
			<code>{claudeCode}</code>
			<Button size="sm" variant="minimal" onclick={() => copy(claudeCode)} disabled={!url}>
				Copy
			</Button>
		</p>
		<Callout intent="primary" title="How sign-in works">
			The app opens uckslice in your browser; you sign in and approve what it may do. The app gets
			its own tokens, which you can disconnect here at any time. Apps must identify themselves with
			a client ID metadata document (Claude, Claude Code and VS Code do); apps that only support
			dynamic client registration can't connect.
		</Callout>
		<ul class="scopes">
			{#each Object.entries(SCOPE_HINTS) as [k, hint] (k)}
				<li><Badge intent="primary">{k.replace('uckslice.', '')}</Badge> {hint}</li>
			{/each}
		</ul>
	</section>

	<section aria-label="Connected apps">
		<h2>Connected apps</h2>
		{#each apps as a (a.id)}
			<div class="app" data-testid="connected-app">
				<div>
					<strong>{a.client_name}</strong>
					{#if a.active}
						<Badge intent="success">connected</Badge>
					{:else}
						<Badge intent="neutral">disconnected</Badge>
					{/if}
					{#each a.scopes as sc (sc)}
						<Badge intent="primary">{sc.replace('uckslice.', '')}</Badge>
					{/each}
					<br />
					<small>
						{a.client_id} · connected {when(a.connected_at)} · last token {when(a.last_used_at)}
					</small>
				</div>
				{#if a.active}
					<Button size="sm" intent="danger" variant="minimal" onclick={() => disconnect(a)}>
						Disconnect
					</Button>
				{/if}
			</div>
		{:else}
			<p><small>{loaded ? 'No apps connected yet.' : 'Loading…'}</small></p>
		{/each}
	</section>
</Page>

<style>
	section {
		margin-bottom: 1.5rem;
	}
	.copy {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex-wrap: wrap;
	}
	.copy code {
		word-break: break-all;
	}
	.scopes {
		list-style: none;
		padding: 0;
	}
	.scopes li {
		margin: 0.25rem 0;
	}
	.app {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 1rem;
		padding: 0.5rem 0;
		border-bottom: 1px solid var(--truss-color-border, #ddd);
	}
	small {
		word-break: break-all;
	}
</style>
