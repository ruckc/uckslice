# MCP server

The api exposes an MCP server (Streamable HTTP) at `/mcp` (nginx routes `/mcp` to the api; rprox routes `/` to nginx).
It uses the same job, profile and OctoPrint code paths as the REST API. Implemented in `api/uckslice/mcp/`.
Requires `mcp>=2,<3` (the v2 SDK: `MCPServer`, formerly FastMCP). DNS-rebinding host checks are disabled because the
endpoint sits behind a proxy and requires a bearer token.

## Auth

Bearer tokens. Only SHA-256 hashes are stored in SQLite (`api_tokens`); the secret is returned once at creation.

```
curl -X POST http://pi/api/tokens -H 'Content-Type: application/json' -d '{"name":"claude-desktop"}'
# -> {"id":1,"name":"claude-desktop","prefix":"uck_abcd","token":"uck_..."}   (save it now)
curl http://pi/api/tokens                 # list (no secrets)
curl -X DELETE http://pi/api/tokens/1     # revoke
```

`/mcp` without a valid `Authorization: Bearer <token>` returns 401. `/api/tokens` is as open as the rest of `/api`
unless `UCKSLICE_ADMIN_TOKEN` is set, in which case managing tokens requires that value as a bearer token
(recommended once the service is internet-facing).

## Tools

Every tool carries a title and all four hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).
All slicing options are explicit parameters (no defaults) so results never depend on server defaults.

| Tool | readOnly | destructive | idempotent | openWorld | Notes |
|---|---|---|---|---|---|
| `list_printers` | yes | no | yes | no | ids, bed, nozzles, key configured, readiness |
| `list_profiles` | yes | no | yes | no | printers, nozzles, filaments, fragments, derived (empty until supported) |
| `upload_model` | no | no | yes | no | base64 + filename -> `model_ref` |
| `submit_slice_job` | no | no | no | no | `printer, nozzle, filament, brick_layers` + `model_ref` or `model_base64`+`model_filename` |
| `get_job` | yes | no | yes | no | status, options, error, optional log |
| `list_jobs` | yes | no | yes | no | newest first |
| `get_gcode_preview` | yes | no | yes | no | layer count, per-feature extrusion stats, bounding box, time/filament estimates, `gcode_url` (`/api/jobs/{id}/gcode`) |
| `send_job_to_printer` | no | no | yes | yes | uploads + selects in OctoPrint; never prints |
| `start_print` | no | **yes** | no | yes | `printer, job_id, confirm=true`; gated by readiness (below) |
| `get_printer_status` | yes | no | yes | yes | state, temps, progress, current job, readiness |
| `request_operator_action` | no | no | no | yes | `printer, action (clear_bed/change_filament/change_nozzle/other), message`; records a request + notifies a human |

`start_print` returns an error unless `confirm` is exactly `true`; clients should only set it after the user approves.
It also refuses if the job is not done, was sliced for another printer, or the printer is not operational or busy.
`model_ref` values resolve only inside `<data_dir>/models/` (path traversal is rejected).
There are deliberately no motion, heater, fan, raw G-code or file-deletion tools.

## Operator handshake (model drives, humans reset)

Per printer, a human declares `needs_reset | ready`, the loaded filament (an id from the profile filament list) and
nozzle size, via `GET/PUT /api/printers/{id}/readiness` (`{"state":"ready","filament":"pla","nozzle":"0.4"}`).
No record means `needs_reset`. `start_print` refuses unless the state is `ready` AND the job's filament and nozzle
equal the declared ones; the error names what is missing or mismatched. There is no override. A successful start
flips the printer to `needs_reset`. `list_printers` and `get_printer_status` expose readiness.

When refused, the model calls `request_operator_action`; open requests are listed at `GET /api/operator-requests`
(marked resolved when the printer is marked ready, or via `POST /api/operator-requests/{id}/resolve`).

Integration hooks (import-safe, `api/uckslice/`):
- `readiness.mark_needs_reset(printer_id, reason)`, `readiness.mark_ready(printer_id, filament, nozzle)`,
  `readiness.get_readiness(printer_id)`: for the print-end watcher (call `mark_needs_reset` when a print ends).
  The app binds the DB at startup (`readiness.bind(db)`).
- `notify.notify(event, payload)` routes to the push service (see docs/pwa-push.md). `request_operator_action`
  sends event `operator_action_requested` with `title`, `body`, `url`, `tag`.
- The app registers `watcher.on_print_end` so every finished/failed/cancelled print calls
  `readiness.mark_needs_reset`.

## Client config

```
claude mcp add --transport http uckslice http://pi/mcp --header "Authorization: Bearer uck_..."
```

```json
{ "mcpServers": { "uckslice": { "type": "http", "url": "http://pi/mcp",
  "headers": { "Authorization": "Bearer uck_..." } } } }
```
