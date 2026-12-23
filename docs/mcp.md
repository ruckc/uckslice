# MCP server

The api exposes an MCP server (Streamable HTTP) at `/mcp` (the enzarb Exposure routes `/mcp` to the api).
It uses the same job, profile and uckprint code paths as the REST API. Implemented in `api/uckslice/mcp/`.
Requires `mcp>=2,<3` (the v2 SDK: `MCPServer`, formerly FastMCP). DNS-rebinding host checks are disabled because the
endpoint sits behind a proxy and requires an OAuth access token.

## Auth

See [auth.md](auth.md). `/mcp` is an OAuth 2.1 protected resource: interactive clients discover the authorization
server from the 401 challenge, identify themselves with a client ID metadata document URL (CIMD; no dynamic registration), and sign in through uckslice (which delegates to Google or another
OIDC provider). Per-tool scopes `uckslice.read|slice|print` are enforced. OAuth is the only way in: there are no static
tokens. The **MCP** page (avatar menu) shows the server URL and the connected apps, each of which can be disconnected.

## Tools

Every tool carries a title and all four hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).
All slicing options are explicit parameters (no defaults) so results never depend on server defaults.

| Tool | readOnly | destructive | idempotent | openWorld | Notes |
|---|---|---|---|---|---|
| `list_printers` | yes | no | yes | no | ids, bed, nozzles, readiness (from uckprint) |
| `list_profiles` | yes | no | yes | no | printers, nozzles, filaments, fragments, derived (empty until supported) |
| `upload_model` | no | no | yes | no | base64 + filename -> `model_ref`; also adds it to the catalog (`model_id`). Optional `folder` (path like `Garage/Hooks`, created if missing, case-insensitive reuse; not the locked Calibration folder), `name`, `tags`, `notes`; for bytes already in the catalog only the given ones change |
| `submit_slice_job` | no | no | no | no | `printer, nozzle, filament, brick_layers` + `model_ref` or `model_base64`+`model_filename`; `model_id` links the job (a new G-code version) to a catalog model |
| `get_job` | yes | no | yes | no | status, options, error, optional log |
| `list_jobs` | yes | no | yes | no | newest first |
| `get_gcode_preview` | yes | no | yes | no | layer count, per-feature extrusion stats, bounding box, time/filament estimates, `gcode_url` (`/api/jobs/{id}/gcode`) |
| `send_job_to_printer` | no | no | yes | yes | queues the G-code in uckprint on hold (`hold=true`); never prints; returns `uckprint_job_id` |
| `start_print` | no | **yes** | no | yes | `printer, job_id, confirm=true`; releases the held uckprint job with `require_ready` (below) |
| `get_printer_status` | yes | no | yes | yes | uckprint connection and state, temps, progress, current job, queue, readiness |
| `request_operator_action` | no | no | no | yes | `printer, action (clear_bed/change_filament/change_nozzle/other), message`; records a request + notifies a human |
| `list_models` | yes | no | yes | no | catalog: `folder` path (or `/unfiled`), `tags` (all must match), `query`, `include_subfolders`; with print success/failure counts |
| `get_model` | yes | no | yes | no | one model: G-code versions (slicer version, settings hash, options) and its print log |
| `organize_model` | no | no | yes | no | rename, move to a `folder` path (created if missing), set `tags` or `notes` |
| `record_print_result` | no | no | yes | no | `print_id, verdict (success/failure), notes`, `pick` (benchmark prints: the best section's value): judge a logged print |
| `list_benchmarks` | yes | no | yes | no | calibration benchmarks for a printer, nozzle and filament: what they test, how to read them, parameters and defaults |
| `run_benchmark` | no | no | no | no | `benchmark, printer, nozzle, filament, params?, rot_z?, x?, y?`: generate the model and queue its slice with the sweep (bed center unless x/y; rot_z turns it about Z); never prints |
| `calibration_results` | yes | no | yes | no | latest pick or verdict per printer, nozzle, filament and benchmark |
| `list_laser_presets` | yes | no | yes | no | laser material presets (module power, mode, power, speed, passes); unverified starting points |
| `create_laser_job` | no | no | no | no | `model_id, printer, preset?, power_pct?, speed?, passes?, anchor?, rot_z?, scale?, width_mm?, line_interval?, levels?`: laser G-code from an SVG/PNG/JPEG design, relative to the work origin, kept as a version; never starts the laser |

`start_print` returns an error unless `confirm` is exactly `true`; clients should only set it after the user approves.
It also refuses if the job was not sent yet or was sent to another printer.
`model_ref` values resolve only inside `<data_dir>/models/` (path traversal is rejected).
There are deliberately no motion, heater, fan, raw G-code or file-deletion tools.

## Operator handshake (model drives, humans reset)

Per printer, a human declares `needs_reset | ready`, the loaded filament (an id from the profile filament list) and
nozzle size, via `GET/PUT /api/printers/{id}/readiness` (`{"state":"ready","filament":"pla","nozzle":"0.4"}`).
uckslice validates the ids and stores the declaration in **uckprint** (`PUT /printers/{id}/readiness`, with the
signed-in user as `X-Uckprint-Actor`). uckprint enforces the gate: `start_print` sends `PATCH /jobs/{id}`
`{"hold": false, "require_ready": true}`, and uckprint answers 409 unless the printer is `ready` AND the job's filament
and nozzle equal the declared ones; the tool error carries uckprint's reason and the operator action to request.
There is no override. uckprint flips the printer to `needs_reset` when a print starts and ends. `list_printers` and
`get_printer_status` expose readiness; if uckprint can't be reached readiness reads `needs_reset` with the reason.

When refused, the model calls `request_operator_action`; open requests stay in uckslice, are listed at
`GET /api/operator-requests` (marked resolved when the printer is marked ready, or via
`POST /api/operator-requests/{id}/resolve`) and send a push notification (`notify.notify`, see docs/pwa-push.md).
See [uckprint.md](uckprint.md) for the whole integration.

## Client config

Add `<UCKSLICE_PUBLIC_URL>/mcp` as a remote MCP server; the client opens the browser to sign in and approve.

- Claude (web, desktop): Settings, Connectors, add custom connector, the URL.
- Claude Code: `claude mcp add --transport http uckslice https://slice.ruck.io/mcp`, then `/mcp` to sign in.
- VS Code: `{"servers": {"uckslice": {"type": "http", "url": "https://slice.ruck.io/mcp"}}}` in `mcp.json`.

The client's metadata host must be on the environment's egress allow-list (see [deploy-enzarb.md](deploy-enzarb.md)):
`claude.ai` for Claude and Claude Code, `vscode.dev` for VS Code.
