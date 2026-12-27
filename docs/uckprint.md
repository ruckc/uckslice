# uckprint integration

uckslice drives the printers only through [uckprint](https://github.com/ruckc/uckprint), the print server on the Pi
that owns both serial ports, the per-printer queues, readiness and the cameras. There is no OctoPrint path left in
uckslice: a printer that uckprint has **released** to OctoPrint shows as `released` and uckslice can't print on
it until uckprint claims it back.

| Setting | Where | Value |
|---|---|---|
| `UCKSLICE_UCKPRINT_URL` | ConfigMap `uckslice-config` | `http://192.168.23.78/print/api/v1` (through rprox on the Pi) |
| `UCKSLICE_UCKPRINT_TOKEN` | Secret `uckslice-secrets` | `upk_...` with scopes `printers:read camera:read jobs:write printers:operate printers:control` |
| `UCKSLICE_UCKPRINT_EVENTS` | env, optional | `0` disables the event stream (push notifications for prints) |

Without URL and token the printer cards say "not configured", readiness reads `needs_reset` and sends answer 409.

## What happens where

| Step | uckslice | uckprint call |
|---|---|---|
| Send (`POST /api/jobs/{id}/send`, `resend`, MCP `send_job_to_printer`) | background worker, `jobs.send_status`; only to the printer the job was sliced for (another printer: 422, slice again) | `POST /jobs` multipart (`job` JSON, `file`) with `hold: true`, `requirements {nozzle, filament}`, `source {system: uckslice, ref: <job id>, url}`, `Idempotency-Key: uckslice-job-<id>-<random per send>` (a restart retry reuses it) |
| Print (web, `POST /api/jobs/{id}/print`) | follows the printer (`GET /api/jobs/{id}/print-status` `action`): **print** when it is connected, idle and its queue is empty (needs `confirm`: sets readiness `ready` with the job's filament and nozzle, then `require_ready: true`); **queue** when it is busy or others wait (no confirm, readiness untouched, `require_ready: false`); **none** when the job is already queued/printing. Reuses what uckprint has: releases a held upload, reprints an ended one, else uploads with `hold: false` | `PUT /printers/{id}/readiness`; `PATCH /jobs/{id}` `{hold: false, require_ready}`, `POST /jobs/{id}/reprint` or `POST /jobs` |
| Queue (web `/queue`, printer pages; `GET /api/printers/{id}/queue`, `DELETE .../queue/{uckprint id}`, `POST .../start-next`) | uckprint's queued jobs in order, linked to uckslice jobs when theirs; remove = cancel the queued job; Start next (idle printer, `confirm`) sets readiness to the next job's filament and nozzle so uckprint starts it. Deleting a uckslice job cancels its queued uckprint job | `GET /jobs?printer=&state=queued`, `POST /jobs/{id}/actions` cancel, `PUT /printers/{id}/readiness` |
| Past prints (`GET /api/prints/recent`) | the prints log (from uckprint events), newest first, with Print again | none |
| Pause, resume, cancel (printer page, `POST /api/printers/{id}/job-action`) | the printer's current job | `POST /jobs/{id}/actions` `{"action": ...}` (cancel with a reason) |
| Start (MCP `start_print`, confirm-gated) | checks the job was sent to that printer | `PATCH /jobs/{uckprint id}` `{"hold": false, "require_ready": true}`; 409 `printer_not_ready` / `requirements_mismatch` becomes the tool error with the operator action to request |
| Readiness (Printers page, `GET/PUT /api/printers/{id}/readiness`) | validates filament and nozzle ids; resolves open operator requests on `ready` | `GET/PUT /printers/{id}/readiness` |
| Status (`GET /api/printers/{id}/status`, MCP `get_printer_status`) | maps to the card's shape | `GET /printers/{id}` (connection, state, heaters, current job, progress, queue) |
| Print notifications | push events `print_*`, `needs_reset` | SSE `GET /events` (`job.state`), resumed with `Last-Event-ID` |
| Operator requests (MCP `request_operator_action`) | stored and notified in uckslice only | none |

Every write carries `X-Uckprint-Actor` (the signed-in user's email, or the MCP caller) so uckprint's audit trail shows
who released a job or declared a printer ready.

uckprint enforces the start gate itself and also auto-starts a queued (not held) job when the printer is ready with the
right filament and nozzle. A plain send therefore uses `hold: true`: nothing prints until someone releases it. Only the
web's Print, where the person has just confirmed the printer at the machine, uploads with `hold: false`.

## Testing

`pytest` runs against a fake uckprint (`tests/conftest.py`, `FakeUckprint`) that enforces the same gate and
idempotency. `tests/test_uckprint_live.py` runs the whole flow (send, refused start, ready, start, print to completion,
notifications, back to `needs_reset`) against a real uckprint with simulated printers; it is skipped unless
`UCKSLICE_TEST_UCKPRINT_URL` and `UCKSLICE_TEST_UCKPRINT_TOKEN` are set:

```sh
docker run -d --name uckprint-sim -p 8080:8080 \
  -v $PWD/config.sim.toml:/etc/uckprint/config.toml:ro ghcr.io/ruckc/uckprint   # config.sim.toml from ruckc/uckprint
docker exec uckprint-sim uckprint token create --name uckslice \
  --scope "printers:read camera:read jobs:write printers:operate printers:control"
UCKSLICE_TEST_UCKPRINT_URL=http://localhost:8080/api/v1 UCKSLICE_TEST_UCKPRINT_TOKEN=upk_... pytest tests/test_uckprint_live.py
```

Never point the live test at real printers: it prints.

## Cameras

uckprint's cameras (API v1 `/cameras`, scope `camera:read`) are relayed by the api, so they stay behind uckslice's login
and the uckprint token never reaches the browser (`api/uckslice/camera.py`):

| Path | |
|---|---|
| `GET /api/cameras` | uckprint's camera list (id, printer, size, max fps) |
| `GET /api/cameras/{id}/snapshot` | one JPEG (`Cache-Control: no-store`, `X-Frame-Time`); 503 when the camera has no frame |
| `GET /api/cameras/{id}/stream?fps=N` | uckprint's MJPEG stream passed through unbuffered; `fps` is clamped to 0.2..2 (about 600 KB/s at 1280x720 and 2 fps) |

Each printer card (Printers page and `/printers/<id>`) shows its cameras (`camera_ids` from the printer status) live: the
stream plays while the tab is visible and stops while it is hidden; if it drops, a snapshot every 3 s stands in and the
stream is retried every 15 s. uckprint starts pulling a camera only while
someone watches, so the first frame after a quiet period takes about a second.

## Firmware

uckprint builds the printers' firmware into its image (today the Ender 5's Klipper MCU firmware for the BTT SKR Mini E3
v3, from `deploy/klipper/firmware/*.config` in ruckc/uckprint, at the same Klipper commit as its klippy host). uckslice
relays the downloads behind its login (`api/uckslice/firmware.py`), so everything about the printers is in one place:

| Path | |
|---|---|
| `GET /api/firmware` | uckprint's images: name, description, Klipper version, SHA-256, size, and the uckslice printer it is for (by name prefix, `ender5-…`) |
| `GET /api/firmware/{name}/firmware.bin` | the image, as `firmware.bin` (the name the board's bootloader looks for), with `X-Sha256` |
| `GET /api/firmware/{name}/firmware.config` | the Klipper build config it was made from |

The Printers page lists them under **Firmware** (hidden when uckprint has none or is unreachable) with the flashing steps:
check the hash, copy `firmware.bin` to the root of a FAT32 SD card, insert it in the board and power-cycle; the file is
renamed `FIRMWARE.CUR` when it worked. uckslice never flashes anything itself. Flash only a build from the same Klipper
version uckprint's klippy runs.
