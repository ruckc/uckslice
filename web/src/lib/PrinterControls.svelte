<script lang="ts">
	import {
		Button,
		Card,
		Checkbox,
		Dialog,
		NumberInput,
		SegmentedControl,
		Slider,
		Switch,
		Textarea,
		toasts
	} from '@ruckc/truss-ui';
	import { onMount } from 'svelte';
	import { jobsApi } from './jobs';
	import {
		operatorApi,
		poll,
		type ControlAction,
		type ControlInfo,
		type PrinterInfo,
		type PrinterStatus
	} from './operator.svelte';

	/** Manual control of one printer, relayed to uckprint: emergency stop, firmware restart, temperatures, homing,
	 * jogging, extruding, fan, motors off, queue pause and a G-code console. Motion is greyed out while a job runs
	 * (uckprint refuses it); temperatures, fan and the emergency stop always work. What the firmware answers to a
	 * command (e.g. "Must home axis first") is shown under it. */
	let { printer }: { printer: PrinterInfo } = $props();

	let status = $state<PrinterStatus | null>(null);
	let info = $state<ControlInfo | null>(null);
	let busy = $state(false);
	let step = $state('10');
	let length = $state('10');
	let nozzleT = $state<number | null>(null);
	let bedT = $state<number | null>(null);
	let fan = $state(0);
	let replies = $state<string[]>([]);
	let replyFor = $state('');
	let gcodeText = $state('');
	let whilePrinting = $state(false);

	async function refresh() {
		try {
			status = await operatorApi.status(printer.id);
		} catch {
			/* keep the last */
		}
	}
	onMount(() => {
		void refresh();
		operatorApi
			.controls(printer.id)
			.then((c) => (info = c))
			.catch(() => {});
		return poll(refresh, 3000);
	});

	const live = $derived(status?.available ? status : null);
	const connected = $derived(live?.connection === 'connected');
	const jobRunning = $derived(
		!!live && ['printing', 'pausing', 'paused', 'starting', 'cancelling'].includes(live.state)
	);
	const errored = $derived(!!live && (live.state === 'error' || live.connection === 'error'));
	const canMove = $derived(connected && !jobRunning && !busy);
	// paused at an overprint colour swap: uckprint allows extruding (load and purge), not moving or homing
	const atSwap = $derived(!!live?.current_job?.filament_swap && live?.state === 'paused');
	const canExtrude = $derived(canMove || (connected && atSwap && !busy));
	const toolhead = $derived(
		(live as { toolhead?: { tool?: string } | null } | null)?.toolhead?.tool ?? 'fdm'
	);
	const fdm = $derived(toolhead === 'fdm' || toolhead == null);
	const t = (k: string) => live?.temperatures[k];
	const hotEnough = $derived((t('tool0')?.actual ?? 0) >= (info?.extrude_min_c ?? 170));
	const retractMax = $derived(info?.retract_max_mm ?? 1.5);
	const queuePaused = $derived(!!live?.queue.paused);
	const fmt = (v: number | null | undefined) => (v == null ? '–' : `${v.toFixed(0)}°C`);

	/** read the printer's replies for a few seconds after a command */
	async function watchReplies(label: string, since: number) {
		replyFor = label;
		replies = [];
		for (let i = 0; i < 6; i++) {
			await new Promise((r) => setTimeout(r, 1000));
			try {
				const r = await operatorApi.console(printer.id, since);
				replies = r.lines.map((l) => l.line);
			} catch {
				break;
			}
		}
	}

	async function send(label: string, body: ControlAction) {
		busy = true;
		try {
			const r = await operatorApi.control(printer.id, body);
			void watchReplies(label, r.at - 0.5);
			void refresh();
		} catch (e) {
			toasts.danger(`${label}: ${e instanceof Error ? e.message : e}`);
		} finally {
			busy = false;
		}
	}
	// CNC: homing clears the work origin (uckprint sends G92 for Set origin), so ask first
	let homeAsk = $state<{ label: string; axes: ('x' | 'y' | 'z')[] } | null>(null);
	let homeOpen = $state(false);
	function home(label: string, axes: ('x' | 'y' | 'z')[]) {
		if (toolhead === 'cnc') {
			homeAsk = { label, axes };
			homeOpen = true;
		} else void send(label, { action: 'home', axes });
	}
	const jog = (axis: 'x' | 'y' | 'z', dir: 1 | -1) => {
		const d = Number(step) * dir;
		return send(`Move ${axis.toUpperCase()} ${d > 0 ? '+' : ''}${d} mm`, {
			action: 'move',
			[axis]: d,
			...(axis === 'z' ? { speed_mm_s: 5 } : {})
		});
	};

	// the fan follows the slider once it rests for a moment
	let fanSent = 0;
	$effect(() => {
		const v = fan;
		if (v === fanSent) return;
		const tm = setTimeout(() => {
			fanSent = v;
			void send(`Fan ${v}%`, { action: 'fan', speed: v / 100 });
		}, 700);
		return () => clearTimeout(tm);
	});

	async function sendGcode() {
		const lines = gcodeText
			.split('\n')
			.map((l) => l.trim())
			.filter(Boolean);
		if (!lines.length) return;
		busy = true;
		try {
			const r = await operatorApi.gcode(printer.id, lines, whilePrinting);
			void watchReplies(lines.join(' · '), r.at - 0.5);
		} catch (e) {
			toasts.danger(`G-code: ${e instanceof Error ? e.message : e}`);
		} finally {
			busy = false;
		}
	}
	// global: every print records a timelapse where the printer can
	let tlAlways = $state<boolean | null>(null);
	onMount(() => {
		jobsApi
			.timelapseSetting()
			.then((r) => (tlAlways = r.always))
			.catch(() => {});
	});
	async function setTimelapse(on: boolean) {
		try {
			tlAlways = (await jobsApi.setTimelapseSetting(on)).always;
			toasts.success(on ? 'Every print records a timelapse' : 'Timelapses off');
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}

	async function queueToggle() {
		try {
			await operatorApi.queueOp(printer.id, queuePaused ? 'resume' : 'pause');
			toasts.success(queuePaused ? 'Queue resumed' : 'Queue paused: nothing new starts');
			void refresh();
		} catch (e) {
			toasts.danger(e instanceof Error ? e.message : String(e));
		}
	}
</script>

<Card padding="md" data-testid="printer-controls">
	{#snippet header()}
		<div class="head">
			<strong>Controls</strong>
			<div class="stops">
				{#if errored}
					<Button
						size="sm"
						variant="tonal"
						icon="refresh"
						onclick={() => send('Restart firmware', { action: 'connect' })}
					>
						Restart firmware
					</Button>
				{/if}
				<!-- always available, no confirmation: it has to work in a hurry -->
				<Button
					size="sm"
					intent="danger"
					icon="ban"
					disabled={!live}
					onclick={() => send('Emergency stop', { action: 'emergency_stop' })}
				>
					Emergency stop
				</Button>
			</div>
		</div>
	{/snippet}

	{#if !live}
		<p class="muted">{status && !status.available ? status.message : 'Loading…'}</p>
	{:else}
		{#if !connected}
			<p class="warn">Printer is {live.connection}; controls need it connected.</p>
		{:else if jobRunning}
			<p class="muted">A job is running: movement is off; temperatures and the fan still work.</p>
		{/if}

		<section aria-label="Temperatures">
			<h3>Temperatures</h3>
			<div class="temps">
				<span class="k">Nozzle</span>
				<span>{fmt(t('tool0')?.actual)} → {fmt(t('tool0')?.target)}</span>
				<NumberInput
					ariaLabel="Nozzle target °C"
					min={0}
					max={info?.nozzle_max_c ?? 250}
					bind:value={nozzleT}
					disabled={!connected}
				/>
				<Button
					size="sm"
					variant="tonal"
					icon="tick"
					aria-label="Set nozzle temperature"
					disabled={!connected || busy || nozzleT == null}
					onclick={() =>
						send(`Nozzle ${nozzleT} °C`, {
							action: 'set_temperature',
							heater: 'tool0',
							target: Number(nozzleT)
						})}
				/>
				<span class="k">Bed</span>
				<span>{fmt(t('bed')?.actual)} → {fmt(t('bed')?.target)}</span>
				<NumberInput
					ariaLabel="Bed target °C"
					min={0}
					max={info?.bed_max_c ?? 100}
					bind:value={bedT}
					disabled={!connected}
				/>
				<Button
					size="sm"
					variant="tonal"
					icon="tick"
					aria-label="Set bed temperature"
					disabled={!connected || busy || bedT == null}
					onclick={() =>
						send(`Bed ${bedT} °C`, {
							action: 'set_temperature',
							heater: 'bed',
							target: Number(bedT)
						})}
				/>
			</div>
			<div class="row">
				{#each info?.presets ?? [] as p (p.filament)}
					<Button
						size="sm"
						variant="tonal"
						disabled={!connected || busy}
						onclick={async () => {
							nozzleT = p.nozzle;
							bedT = p.bed;
							await send(`${p.filament.toUpperCase()} nozzle`, {
								action: 'set_temperature',
								heater: 'tool0',
								target: p.nozzle
							});
							if (p.bed)
								await send(`${p.filament.toUpperCase()} preheat`, {
									action: 'set_temperature',
									heater: 'bed',
									target: p.bed
								});
						}}
					>
						{p.filament.toUpperCase()}
						{p.nozzle}/{p.bed}
					</Button>
				{/each}
				<Button
					size="sm"
					variant="minimal"
					disabled={!connected || busy}
					onclick={() => send('Cool down', { action: 'cooldown' })}
				>
					Cool down
				</Button>
			</div>
		</section>

		<section aria-label="Movement">
			<h3>Move</h3>
			<SegmentedControl
				label="Step (mm)"
				options={['0.1', '1', '10', '50'].map((v) => ({ value: v, label: v }))}
				value={step}
				onchange={(v) => (step = String(v))}
			/>
			<div class="jog">
				<div class="pad">
					<span></span>
					<Button
						icon="arrow-up"
						aria-label={`Y +${step} mm`}
						disabled={!canMove}
						onclick={() => jog('y', 1)}
					/>
					<span></span>
					<Button
						icon="arrow-left"
						aria-label={`X -${step} mm`}
						disabled={!canMove}
						onclick={() => jog('x', -1)}
					/>
					<Button
						icon="home"
						aria-label="Home X and Y"
						disabled={!canMove}
						onclick={() => home('Home X Y', ['x', 'y'])}
					/>
					<Button
						icon="arrow-right"
						aria-label={`X +${step} mm`}
						disabled={!canMove}
						onclick={() => jog('x', 1)}
					/>
					<span></span>
					<Button
						icon="arrow-down"
						aria-label={`Y -${step} mm`}
						disabled={!canMove}
						onclick={() => jog('y', -1)}
					/>
					<span></span>
				</div>
				<div class="z">
					<Button
						icon="chevron-up"
						aria-label={`Z +${step} mm`}
						disabled={!canMove}
						onclick={() => jog('z', 1)}
					/>
					<span class="k">Z</span>
					<Button
						icon="chevron-down"
						aria-label={`Z -${step} mm`}
						disabled={!canMove}
						onclick={() => jog('z', -1)}
					/>
				</div>
				<div class="homes">
					<Button
						size="sm"
						variant="tonal"
						icon="home"
						disabled={!canMove}
						onclick={() => home('Home all', [])}
					>
						Home all
					</Button>
					{#each ['x', 'y', 'z'] as const as a (a)}
						<Button
							size="sm"
							variant="minimal"
							disabled={!canMove}
							onclick={() => home(`Home ${a.toUpperCase()}`, [a])}
						>
							Home {a.toUpperCase()}
						</Button>
					{/each}
					<Button
						size="sm"
						variant="minimal"
						disabled={!canMove}
						onclick={() => send('Motors off', { action: 'motors_off' })}
					>
						Motors off
					</Button>
				</div>
			</div>
			{#if toolhead === 'cnc'}
				<div class="homes" data-testid="work-origin">
					<Button
						size="sm"
						variant="tonal"
						disabled={!canMove}
						onclick={() => send('Set Z origin', { action: 'set_work_origin', axes: ['z'] })}
					>
						Set Z origin here
					</Button>
					<Button
						size="sm"
						variant="minimal"
						disabled={!canMove}
						onclick={() => send('Set X/Y origin', { action: 'set_work_origin', axes: ['x', 'y'] })}
					>
						Set X/Y origin here
					</Button>
				</div>
				<p class="muted small">
					CNC: jog the bit to the stock top and set Z there after every bit change; set X/Y once per
					part. Homing clears the origin.
				</p>
			{/if}
			<p class="muted small">After motors off or a restart, home before moving.</p>
		</section>

		{#if fdm}
			<section aria-label="Extruder">
				<h3>Extrude</h3>
				<SegmentedControl
					label="Length (mm)"
					options={['1', '5', '10', '50', '100'].map((v) => ({ value: v, label: v }))}
					value={length}
					onchange={(v) => (length = String(v))}
				/>
				<div class="row">
					<Button
						size="sm"
						variant="tonal"
						icon="arrow-down"
						disabled={!canExtrude || !hotEnough}
						disabledReason={hotEnough ? undefined : `Nozzle below ${info?.extrude_min_c ?? 170}°C`}
						onclick={() =>
							send(`Extrude ${length} mm`, { action: 'extrude', length_mm: Number(length) })}
					>
						Extrude
					</Button>
					<!-- a plain retract is capped: long slow retracts jam an all-metal hotend -->
					<Button
						size="sm"
						variant="tonal"
						icon="arrow-up"
						disabled={!canExtrude || !hotEnough}
						disabledReason={hotEnough ? undefined : `Nozzle below ${info?.extrude_min_c ?? 170}°C`}
						onclick={() =>
							send(`Retract ${retractMax} mm`, { action: 'extrude', length_mm: -retractMax })}
					>
						Retract {retractMax} mm
					</Button>
					<Button
						size="sm"
						variant="tonal"
						icon="upload"
						disabled={!canExtrude || !hotEnough}
						disabledReason={hotEnough
							? undefined
							: `Heat the nozzle to at least ${info?.extrude_min_c ?? 170}°C`}
						onclick={() => send('Unload filament', { action: 'unload' })}
					>
						Unload filament
					</Button>
				</div>
				<p class="muted small">
					Unload pushes 10 mm to form a clean tip, then pulls 80 mm out fast; release the extruder
					lever and pull the rest by hand.
				</p>
			</section>

			<section aria-label="Fan">
				<h3>Part fan</h3>
				<Slider
					label="Fan"
					min={0}
					max={100}
					step={5}
					bind:value={fan}
					format={(n) => `${n}%`}
					disabled={!connected}
				/>
			</section>
		{/if}

		{#if live.timelapse_supported && tlAlways !== null}
			<section aria-label="Timelapse">
				<Switch
					checked={tlAlways}
					onchange={setTimelapse}
					label="Timelapse every print"
					description="Parks the head out of view at each layer (about 3 s per layer). Videos are in Queue → Past prints."
				/>
			</section>
		{/if}

		<section aria-label="Queue control">
			<Button size="sm" variant="tonal" icon={queuePaused ? 'play' : 'pause'} onclick={queueToggle}>
				{queuePaused ? 'Resume queue' : 'Pause queue'}
			</Button>
			<span class="muted small">
				{queuePaused
					? 'Nothing new starts until resumed.'
					: 'Waiting jobs start when the printer is ready.'}
			</span>
		</section>

		{#if replyFor}
			<section class="replies" aria-label="Printer replies" aria-live="polite">
				<h3>{replyFor}</h3>
				{#if replies.length}
					<pre>{replies.join('\n')}</pre>
				{:else}
					<p class="muted small">Sent; no reply from the printer (yet).</p>
				{/if}
			</section>
		{/if}

		<details class="console">
			<summary>Advanced: G-code console</summary>
			<p class="muted small">
				Sent to the firmware as typed, under your name. SAVE_CONFIG and FIRMWARE_RESTART restart
				Klipper; PID_CALIBRATE heats the nozzle on its own.
			</p>
			<Textarea label="G-code" mono rows={3} bind:value={gcodeText} placeholder="QUERY_ENDSTOPS" />
			{#if jobRunning}
				<Checkbox
					label="Send while printing (live tweaks such as M220/M221 or SET_GCODE_OFFSET; anything else can ruin the print)"
					bind:checked={whilePrinting}
				/>
			{/if}
			<Button
				size="sm"
				variant="tonal"
				icon="send"
				disabled={!connected || busy || !gcodeText.trim() || (jobRunning && !whilePrinting)}
				onclick={sendGcode}
			>
				Send
			</Button>
		</details>
	{/if}
</Card>

<Dialog bind:open={homeOpen} title="Home with the CNC module?" size="sm">
	<p>
		Homing clears the work origin. Set X/Y and Z again afterwards before releasing a job, and never
		home between the files of one part.
	</p>
	{#snippet footer()}
		<Button variant="minimal" onclick={() => (homeOpen = false)}>Cancel</Button>
		<Button
			intent="warning"
			icon="home"
			onclick={() => {
				homeOpen = false;
				if (homeAsk) void send(homeAsk.label, { action: 'home', axes: homeAsk.axes });
			}}
		>
			Home anyway
		</Button>
	{/snippet}
</Dialog>

<style>
	.head,
	.stops,
	.row {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		flex-wrap: wrap;
	}
	.head {
		justify-content: space-between;
	}
	section {
		margin-top: 0.75rem;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}
	section[aria-label='Queue control'] {
		flex-direction: row;
		align-items: center;
	}
	h3 {
		margin: 0;
		font-size: 0.875rem;
	}
	.temps {
		display: grid;
		grid-template-columns: max-content max-content 7rem max-content;
		gap: 0.5rem;
		align-items: center;
	}
	.jog {
		display: flex;
		gap: 1.5rem;
		align-items: center;
		flex-wrap: wrap;
	}
	.pad {
		display: grid;
		grid-template-columns: repeat(3, 2.5rem);
		gap: 0.25rem;
	}
	.z {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 0.25rem;
	}
	.homes {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		align-items: flex-start;
	}
	.k,
	.muted {
		color: var(--tr-on-surface-variant);
	}
	.small {
		font-size: 0.8125rem;
		margin: 0;
	}
	.warn {
		color: var(--tr-danger, #b3261e);
	}
	pre {
		margin: 0;
		padding: 0.5rem;
		max-height: 10rem;
		overflow: auto;
		background: var(--tr-surface-container, #f3f3f3);
		border-radius: 4px;
		font-size: 0.8125rem;
	}
	.console {
		margin-top: 0.75rem;
	}
	.console > :global(*) {
		margin-top: 0.5rem;
	}
</style>
