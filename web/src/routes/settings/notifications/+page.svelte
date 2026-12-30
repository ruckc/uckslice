<script lang="ts">
	import { Badge, Button, Callout, Page, Switch, toasts } from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import {
		currentSubscription,
		pushApi,
		pushSupport,
		subscribe,
		unsubscribe,
		type EventInfo,
		type Prefs,
		type PushSupport
	} from '../../../lib/pwa';

	// Optional events are off by default on the server; this only drives the list shown here.
	const FALLBACK: EventInfo[] = [
		{ key: 'print_finished', label: 'Print finished' },
		{ key: 'print_failed', label: 'Print failed or cancelled' },
		{ key: 'slice_finished', label: 'Slice finished' },
		{ key: 'slice_failed', label: 'Slice failed' },
		{ key: 'needs_reset', label: 'Printer needs reset (clear the bed)' },
		{ key: 'operator_action_requested', label: 'Operator action requested (load filament, etc.)' },
		{ key: 'filament_swap', label: 'Filament swap (overprinting: load the next colour)' },
		{ key: 'print_started', label: 'Print started' },
		{ key: 'print_paused', label: 'Print paused' },
		{ key: 'print_resumed', label: 'Print resumed' },
		{ key: 'upload_done', label: 'Upload to printer done' },
		{ key: 'upload_failed', label: 'Upload to printer failed' }
	];
	const ORDER = FALLBACK.map((e) => e.key);

	let support = $state<PushSupport>({ ok: true });
	let events = $state<EventInfo[]>(FALLBACK);
	let endpoint = $state<string | null>(null);
	let prefs = $state<Prefs>({});
	let permission = $state<string>('default');
	let busy = $state(false);
	let error = $state('');

	const subscribed = $derived(endpoint !== null);
	const ordered = $derived([...events].sort((a, b) => ORDER.indexOf(a.key) - ORDER.indexOf(b.key)));

	async function load() {
		support = pushSupport();
		if ('Notification' in window) permission = Notification.permission;
		pushApi
			.events()
			.then((e) => (events = e))
			.catch(() => {});
		if (!support.ok) return;
		try {
			const sub = await currentSubscription();
			if (sub) {
				const st = await pushApi.status(sub.endpoint);
				if (st.subscribed) {
					endpoint = sub.endpoint;
					prefs = st.prefs ?? {};
				} else {
					await sub.unsubscribe(); // server forgot it (pruned); resubscribe explicitly
				}
			}
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		}
	}
	onMount(load);

	async function run(fn: () => Promise<void>) {
		busy = true;
		error = '';
		try {
			await fn();
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
			toasts.danger(error);
		} finally {
			busy = false;
			if ('Notification' in window) permission = Notification.permission;
		}
	}

	const enable = () =>
		run(async () => {
			const sub = await subscribe();
			endpoint = sub.endpoint;
			prefs = (await pushApi.status(sub.endpoint)).prefs ?? {};
			toasts.success('Notifications enabled on this device');
		});
	const disable = () =>
		run(async () => {
			await unsubscribe();
			endpoint = null;
			toasts.success('Notifications disabled on this device');
		});
	const test = () =>
		run(async () => {
			if (endpoint) await pushApi.test(endpoint);
			toasts.success('Test notification sent');
		});
	const toggle = (key: string, on: boolean) =>
		run(async () => {
			if (!endpoint) return;
			prefs = { ...prefs, [key]: on };
			const r = (await pushApi.setPrefs(endpoint, { [key]: on })) as { prefs: Prefs };
			prefs = r.prefs;
		});
</script>

<Page title="Notifications" subtitle="Web Push to this device">
	{#if !support.ok}
		<Callout
			intent={support.reason === 'insecure' ? 'warning' : 'primary'}
			title="Push is not available here"
		>
			{support.message}
		</Callout>
	{/if}
	{#if error}<p role="alert">{error}</p>{/if}

	<section aria-label="Status">
		<p>
			Status:
			{#if !support.ok}
				<Badge intent="neutral" data-testid="push-status">
					{support.reason === 'insecure' ? 'Needs HTTPS' : 'Unavailable'}
				</Badge>
			{:else if permission === 'denied'}
				<Badge intent="danger" data-testid="push-status">Blocked in browser settings</Badge>
			{:else if subscribed}
				<Badge intent="success" data-testid="push-status">Subscribed</Badge>
			{:else}
				<Badge intent="neutral" data-testid="push-status">Not subscribed</Badge>
			{/if}
		</p>
		<p>
			{#if subscribed}
				<Button onclick={disable} disabled={busy}>Disable notifications</Button>
				<Button variant="minimal" onclick={test} disabled={busy}>Send test notification</Button>
			{:else}
				<Button
					onclick={enable}
					disabled={busy || !support.ok || permission === 'denied'}
					disabledReason={support.ok ? 'Notifications are blocked for this site' : 'Needs HTTPS'}
				>
					Enable notifications
				</Button>
			{/if}
		</p>
	</section>

	<section aria-label="Events">
		<h2>Notify me when</h2>
		{#each ordered as e (e.key)}
			<div>
				<Switch
					label={e.label}
					checked={prefs[e.key] ?? false}
					disabled={!subscribed || busy}
					onchange={(on) => toggle(e.key, on)}
				/>
			</div>
		{/each}
		{#if !subscribed}<p><small>Enable notifications to choose events.</small></p>{/if}
	</section>
</Page>
