# PWA and Web Push (#15, #16)

uckslice is an installable PWA (manifest, icons, service worker) with Web Push notifications.
Notifications page: `/settings/notifications`.

## HTTPS requirement

Service workers, install and push only work in a **secure context**: `https://` or `localhost`.
Over plain HTTP (today's `http://192.168.23.78/`) the page feature-detects this and shows
"Needs HTTPS" instead of failing; nothing else in the app is affected. Once the site is served
over HTTPS (#17) the same build works with no change. The service worker is registered by
SvelteKit automatically only where it is available.

## iOS

iOS/iPadOS (16.4+) delivers Web Push only to a PWA **added to the Home Screen** (Share, Add to Home
Screen) and opened from there. In Safari tabs the page reports this instead of offering the button.

## VAPID keys

- Generated on first run into `$UCKSLICE_DATA_DIR/vapid_private.pem` (mode 0600). Never committed.
  Keep it with the data volume: replacing it invalidates every existing subscription.
- Override with `UCKSLICE_VAPID_PRIVATE_KEY` (PEM text, or base64url raw private key).
- `UCKSLICE_VAPID_SUBJECT` sets the contact claim (`mailto:` or `https:`), default `mailto:admin@uckslice.invalid`; set a real one.
- The public key is served at `GET /api/push/vapid-public-key`.

## API (`/api/push`)

| Endpoint | Purpose |
|---|---|
| `GET /vapid-public-key` | application server key |
| `GET /events` | event keys and labels |
| `POST /subscribe` `{subscription, prefs?}` | store/replace a subscription (SQLite `push_subs`) |
| `POST /unsubscribe` `{endpoint}` | remove it |
| `POST /status` `{endpoint}` | `{subscribed, prefs}` |
| `PUT /prefs` `{endpoint, prefs}` | per-event toggles |
| `POST /test` `{endpoint}` | send a test notification to that subscription |

Subscriptions answered with HTTP 404/410 by the push service are pruned automatically.

## Events

| Event | Default | Source |
|---|---|---|
| `print_finished` | on | uckprint events |
| `print_failed` (failed or cancelled) | on | uckprint events |
| `slice_finished` | on | job worker |
| `slice_failed` | on | job worker |
| `needs_reset` ("Ender 5 finished, clear the bed") | on | uckprint events, right after print end |
| `operator_action_requested` (caller-supplied title/body, e.g. "Ender 5: load PETG 0.4") | on | `notify()` |
| `print_started` | off | uckprint events |
| `print_paused` | off | uckprint events |
| `print_resumed` | off | uckprint events |
| `upload_done` | off | send worker (queued on hold in uckprint) |
| `upload_failed` | on | send worker (upload failed) |

## Other modules

- `uckslice.notify.notify(event, payload)`: synchronous, never raises, no-op before app startup.
  `payload` keys: `title`, `body`, `url`, `tag`. Example:
  `notify("operator_action_requested", {"title": "Ender 5: load PETG 0.4"})`.

## uckprint events

`api/uckslice/uckprint_events.py` keeps one Server-Sent Events connection to uckprint's `GET /events` and turns
`job.state` transitions into notifications: started (`starting`/`queued` to `printing`), paused, resumed, finished
(`completed`) and failed or cancelled, each end followed by `needs_reset`. It reconnects with `Last-Event-ID`, so uckprint
replays what was missed during a restart from its ring buffer, and backs off up to 60 s while uckprint is unreachable.
Job names come from uckslice's own jobs (`source_ref` `uckslice:<id>`) or from uckprint. It runs only when
`UCKSLICE_UCKPRINT_URL` and `UCKSLICE_UCKPRINT_TOKEN` are set; `UCKSLICE_UCKPRINT_EVENTS=0` disables it.

## Service worker caching

App shell (built assets, static files, `/`) is precached; navigations fall back to the cached shell
offline. `/api` is never cached except read-only `GET /api/printers`, `/api/profiles` and
`/api/push/events` (network first).

![Notifications page over plain HTTP](pwa-notifications-http.png)

Check with `cd web && npm run build && npm run screenshot:notifications` (also validates the manifest).
Icons: `web/scripts/make-icons.py`.
