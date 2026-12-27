# uckslice

Web-based slicer for two printers, with brick-layer slicing, that sends sliced G-code to
[uckprint](https://github.com/ruckc/uckprint), the print server on the Pi that drives both printers (queued on hold,
never auto-started).

| Printer | Firmware | Bed (mm) | uckprint id |
|---|---|---|---|
| Creality Ender 5, Microswiss NG direct drive, SKR Mini E3 v3 + CR Touch | Marlin 2 | 230 x 225 x 300 | `ender5` |
| Snapmaker 2.0 A350 | Marlin-based | 320 x 350 x 325 | `a350` |

## Architecture

```mermaid
flowchart LR
  user([Browser / MCP client])
  subgraph enz["enzarb environment uckslice (namespace env-uckslice, gVisor, PSA restricted)"]
    exp["Exposure slice<br/>https://slice.ruck.io (Let's Encrypt)<br/>path routes: /api /auth /mcp /authorize /token<br/>/revoke /register /.well-known/oauth-* to api"]
    web["uckslice-web (distroless Node LTS)<br/>SvelteKit 3 + truss-ui<br/>plate view, G-code preview,<br/>profile editor, job queue"]
    api["uckslice-api (FastAPI)<br/>job queue, profile compose,<br/>operator requests, push"]
    orca["OrcaSlicer CLI (PR 8181)<br/>staggered_perimeters = brick layers"]
    data[("/data PVC<br/>jobs, G-code,<br/>profile overrides")]
    pg[("pgop Postgres 19<br/>uckslice-pg")]
    profiles[["profiles/<br/>printer x nozzle x filament<br/>+ brick overlay"]]
  end
  subgraph pi["Raspberry Pi 192.168.23.78 (Docker)"]
    rprox["rprox reverse proxy :80"]
    uckprint["uckprint<br/>serial owner, queue,<br/>readiness gate, cameras"]
    octo["OctoPrint (ender5, a350)<br/>only for a released printer"]
  end
  ender["Ender 5"]
  snap["Snapmaker A350"]

  user --> exp
  exp -->|"/ (default)"| web
  exp -->|"api paths"| api
  api --> orca
  api --- data
  api --- pg
  api --- profiles
  api ==>|"http://192.168.23.78/print/api/v1<br/>POST /jobs (hold), PATCH hold=false + require_ready<br/>readiness, status, SSE /events; bearer upk_ token"| rprox
  rprox --> uckprint
  rprox -.-> octo
  uckprint === ender
  uckprint === snap
  octo -.->|"release / claim"| uckprint
```

Static render: [docs/architecture.png](docs/architecture.png) (source: `docs/architecture.mmd`).

**Flow:** pick a printer, nozzle (0.2/0.4/0.6/0.8) and filament, place the model on the plate,
optionally enable brick layers, and slice. The API composes the layered profile, runs the
OrcaSlicer CLI, and stores the G-code. Review it in the layer preview, then press Print. If the printer is free,
**Print on <printer>** asks you to confirm the bed is clear and the job's filament and nozzle are fitted, then starts
it. If it is busy (or others are waiting), the button is **Add to <printer> queue**. **Queue** (`/queue`) shows per
printer what is printing and what is next (remove a job, or **Start next** after confirming the bed when the printer is
free) and past prints with Print again; a printer's page (`/printers/<id>`) adds the live camera, temperatures and
pause/resume/cancel. The MCP `start_print`
tool releases a held job only after a person marked the printer ready. See [docs/uckprint.md](docs/uckprint.md).

**Catalog:** every model you slice is kept on the **Models** page, organized in folders and tags, with each G-code
version (exact settings, slicer build) and a log of its prints: uckprint reports each print and its outcome, and you mark it
a success or failure. See [docs/catalog.md](docs/catalog.md).

**Calibrate:** benchmark prints (first layer, temperature tower, flow, pressure advance, retraction, cube, fit tolerance, #3DBenchy)
sliced with the sweep applied to the G-code; mark the best section of each print and the Calibrate page keeps what each
printer, nozzle and filament needs. See [docs/calibration.md](docs/calibration.md).

**Laser:** SVG designs (cut, line engrave) and PNG/JPEG images (engrave) in the catalog become laser G-code for the A350's
laser module, with material presets, relative to the work origin set at the machine, sent to uckprint held. See
[docs/laser.md](docs/laser.md).

## Repository layout

| Path | What |
|---|---|
| `web/` | SvelteKit 3 UI with `@ruckc/truss-ui` |
| `api/` | FastAPI backend, Orca engine adapter, uckprint client, tests |
| `profiles/` | Layered printer, nozzle and filament profiles; `compose.py`, `validate.py` |
| `engine/orca/` | Multi-stage Dockerfile that builds OrcaSlicer with brick layers; test slice script |
| `deploy/k8s/` | Kustomize manifests for enzarb (base, `db-external` and `db-statefulset` overlays), pgop and Exposure |
| `deploy/pi/` | Copy of the Pi compose file (source of truth is `/home/ruckc/compose.yaml`; uckprint ships its own) |
| `.github/workflows/` | `orca-engine` (rebuilt only when the Orca pin changes) and `app-images` |

## Images

The Orca engine `ghcr.io/ruckc/uckslice-orca` is built by GitHub Actions (`orca-engine.yml`, amd64 and arm64, public).
The app images `enzarb.io/uckslice-api` (on top of the engine image) and `enzarb.io/uckslice-web` (distroless
Node.js LTS) are built by `app-images.yml` on the enzarb runner, tagged with the commit sha.

## Deploy (enzarb)

uckslice runs in the enzarb environment `uckslice` (namespace `env-uckslice`) at https://slice.ruck.io; see
[docs/deploy-enzarb.md](docs/deploy-enzarb.md) and [docs/deploy-from-sandbox.md](docs/deploy-from-sandbox.md). The Pi runs rprox,
uckprint and OctoPrint; the api reaches uckprint at `http://192.168.23.78/print/api/v1` with the bearer token
`UCKSLICE_UCKPRINT_TOKEN`.

**Authentication is mandatory** and the api will not start without it: set `UCKSLICE_PUBLIC_URL` (https, a public
domain name), `UCKSLICE_SESSION_SECRET` and at least one OIDC provider (Google first) in Secret `uckslice-secrets` and ConfigMap `uckslice-config`; see
[docs/auth.md](docs/auth.md). Then open `UCKSLICE_PUBLIC_URL` and sign in.

## Custom settings and derived profiles

Settings are organized as in OrcaSlicer, generated from `profiles/settings_catalog.json`: Orca's pages as tabs
(Quality, Strength, Speed, Support, Others; Filament, Cooling; Basic information, Extruder, Machine G-code), its option
groups as sections, search across all of them, Basic/Advanced/Expert visibility, and a reset per changed setting.
The same panel is the slicer's **Custom settings** (a model's Slice tab; per-job overrides go to `POST /api/jobs` as the
JSON field `overrides`, validated against the catalog and `profiles/validate.py`) and the **Profiles** page:
`/profiles/printer`, `/profiles/filament`, `/profiles/process`. There you edit a preset's values as they apply; behind
it uckslice keeps layered fragments (shared defaults < printer < nozzle; filament < the printer's filament), and
**Applies to** says where a change is kept (a setting already set for something more specific stays there).
**Saved profiles** (made with "Save as new profile" under Custom settings; `/api/derived-profiles`) keep a named delta on
top of a parent, e.g. "Tree support" or "Strong", and are edited under Process; see `profiles/README.md` for the
catalog generator, the API and the example templates in `profiles/derived_templates/`.

## Brick layers

Uses OrcaSlicer's `staggered_perimeters` from the open upstream PR #8181, pinned in
`engine/orca/Dockerfile` (with a small patch). It staggers perimeters only; infill is not
staggered. The setting is experimental. A newer patent (ADDMAN, 2020) is contested, so the
option is off by default.

## Status

Verified: the full API slice (upload, brick layers on, G-code out) in Docker on amd64, and
multi-arch image builds. Deployed on enzarb (slice test under gVisor, health, auth checks). Sends, the readiness gate, starts and
print notifications are verified end to end against uckprint's simulated printers. Not yet verified: uckprint on the Pi,
the A350 profile, nozzles other than 0.4, and any real print. The Ender 5 probe offset in
firmware is still a placeholder. Work is tracked in GitHub issues.
