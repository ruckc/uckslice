<script lang="ts">
	import { Badge, Button, Callout, Checkbox, Input, Page, toasts } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';

	type Tok = {
		id: number;
		name: string;
		prefix: string;
		created_at: string;
		last_used_at: string | null;
		revoked_at: string | null;
		scopes: string[] | null;
		created_by: string | null;
	};
	const SCOPES = [
		{ key: 'uckslice.read', label: 'read', hint: 'list/get jobs, previews, printer status' },
		{ key: 'uckslice.slice', label: 'slice', hint: 'upload models, slice, send to printer' },
		{ key: 'uckslice.print', label: 'print', hint: 'start prints, request operator actions' }
	];

	let tokens = $state<Tok[]>([]);
	let name = $state('');
	let chosen = $state<Record<string, boolean>>({
		'uckslice.read': true,
		'uckslice.slice': true,
		'uckslice.print': false
	});
	let secret = $state('');
	let busy = $state(false);

	async function load() {
		const r = await fetch('/api/tokens');
		if (r.ok) tokens = await r.json();
	}
	onMount(load);

	async function create() {
		busy = true;
		try {
			const scopes = SCOPES.filter((s) => chosen[s.key]).map((s) => s.key);
			const r = await fetch('/api/tokens', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ name, scopes })
			});
			if (!r.ok) throw new Error((await r.json()).detail ?? `HTTP ${r.status}`);
			secret = (await r.json()).token;
			name = '';
			await load();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}
	async function revoke(t: Tok) {
		const r = await fetch(`/api/tokens/${t.id}`, { method: 'DELETE' });
		if (r.ok) toasts.success(`Revoked ${t.name}`);
		await load();
	}
	const canCreate = $derived(name.trim() !== '' && SCOPES.some((s) => chosen[s.key]));
</script>

<Page
	title="MCP tokens"
	subtitle="Personal access tokens for automation. Interactive MCP clients should sign in with OAuth instead."
>
	{#if secret}
		<Callout intent="warning" title="Copy your token now. It is shown only once.">
			<code data-testid="new-token">{secret}</code>
			<Button size="sm" variant="minimal" onclick={() => (secret = '')}>Done</Button>
		</Callout>
	{/if}

	<section aria-label="Create token">
		<h2>New token</h2>
		<Input label="Name" bind:value={name} placeholder="claude-desktop" />
		{#each SCOPES as s (s.key)}
			<Checkbox label={s.label} description={s.hint} bind:checked={chosen[s.key]} />
		{/each}
		<Button onclick={create} disabled={busy || !canCreate}>Create token</Button>
	</section>

	<section aria-label="Tokens">
		<h2>Tokens</h2>
		{#each tokens as t (t.id)}
			<p>
				<strong>{t.name}</strong> <code>{t.prefix}…</code>
				{#if t.revoked_at}
					<Badge intent="neutral">revoked</Badge>
				{:else}
					<Badge intent="success">active</Badge>
				{/if}
				{#each t.scopes ?? ['all scopes'] as sc (sc)}
					<Badge intent="primary">{sc.replace('uckslice.', '')}</Badge>
				{/each}
				<small>
					created {t.created_at}{t.created_by ? ` by ${t.created_by}` : ''}
					{#if t.last_used_at}, last used {t.last_used_at}{/if}
				</small>
				{#if !t.revoked_at}
					<Button size="sm" intent="danger" variant="minimal" onclick={() => revoke(t)}>
						Revoke
					</Button>
				{/if}
			</p>
		{:else}
			<p><small>No tokens yet.</small></p>
		{/each}
	</section>
</Page>
