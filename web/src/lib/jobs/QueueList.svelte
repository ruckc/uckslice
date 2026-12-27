<script lang="ts">
	import { Button, ConfirmPopover, toasts } from '@ruckc/truss-ui';
	import { operatorApi, type QueueItem } from '../operator.svelte';

	/** A printer's queue as uckprint has it (first starts first). When the printer is idle and something waits, one
	 * "Start next" asks the person to confirm the bed and that job's filament and nozzle. */
	let {
		printerId,
		printerName,
		idle,
		items,
		onchange
	}: {
		printerId: string;
		printerName: string;
		/** connected and idle: the next job can start */
		idle: boolean;
		items: QueueItem[];
		onchange: () => void;
	} = $props();

	let busy = $state(false);
	const next = $derived(items.find((q) => !q.held)); // uckprint skips held jobs
	const jobHref = (q: QueueItem) =>
		q.job_id ? (q.model_id ? `/models/${q.model_id}/jobs/${q.job_id}` : `/jobs/${q.job_id}`) : null;

	async function run(fn: () => Promise<unknown>, ok: string) {
		busy = true;
		try {
			await fn();
			toasts.success(ok);
			onchange();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		} finally {
			busy = false;
		}
	}
</script>

{#if items.length}
	<ol class="queue" aria-label={`${printerName} queue`}>
		{#each items as q, i (q.uckprint_job_id)}
			<li>
				<span class="n">{i + 1}</span>
				<span class="what">
					{#if jobHref(q)}<a href={jobHref(q)}>{q.name}</a>{:else}{q.name}{/if}
					<small>
						{q.tool === 'fdm'
							? `${(q.filament ?? '').toUpperCase()} · ${q.nozzle} mm`
							: q.tool}{q.held ? ' · held, won’t start on its own' : ''}{q.job_id
							? ''
							: ' · not from uckslice'}
					</small>
				</span>
				<ConfirmPopover
					message={`Remove ${q.name} from the ${printerName} queue?`}
					confirmLabel="Remove"
					intent="danger"
					onconfirm={() =>
						run(
							() => operatorApi.removeFromQueue(printerId, q.uckprint_job_id),
							`Removed ${q.name} from the queue`
						)}
				>
					{#snippet trigger(props)}
						<Button
							size="sm"
							variant="minimal"
							intent="danger"
							icon="trash"
							aria-label={`Remove ${q.name} from the queue`}
							disabled={busy}
							{...props}
						/>
					{/snippet}
				</ConfirmPopover>
			</li>
		{/each}
	</ol>
	{#if idle && next && next.tool === 'fdm'}
		<ConfirmPopover
			message={`Bed clear, ${(next.filament ?? '').toUpperCase()} loaded and the ${next.nozzle} mm nozzle fitted on ${printerName}?`}
			confirmLabel="Start"
			onconfirm={() => run(() => operatorApi.startNext(printerId), `Starting ${next.name}`)}
		>
			{#snippet trigger(props)}
				<Button size="sm" intent="primary" icon="play" disabled={busy} {...props}>
					Start next: {next.name}
				</Button>
			{/snippet}
		</ConfirmPopover>
	{/if}
{:else}
	<p class="muted">Nothing waiting.</p>
{/if}

<style>
	.queue {
		list-style: none;
		margin: 0 0 0.5rem;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}
	li {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.n {
		width: 1.5rem;
		text-align: right;
		color: var(--tr-on-surface-variant);
	}
	.what {
		flex: 1;
		display: flex;
		flex-direction: column;
	}
	small,
	.muted {
		color: var(--tr-on-surface-variant);
	}
	.muted {
		margin: 0;
	}
</style>
