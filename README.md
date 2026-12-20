# uckslice

Web-based slicer for two printers, with brick-layer slicing, that sends sliced G-code straight
to their OctoPrint servers (upload and select, never auto-start).

| Printer | Firmware | Bed (mm) | OctoPrint |
|---|---|---|---|
| Creality Ender 5, Microswiss NG direct drive, SKR Mini E3 v3 + CR Touch | Marlin 2 | 230 x 225 x 300 | `/ender5` |
| Snapmaker 2.0 A350 | Marlin-based | 320 x 350 x 325 | `/a350` |

## Architecture

```mermaid
flowchart LR
  user([Browser])
  subgraph pi["Raspberry Pi 192.168.23.78 (arm64, Docker)"]
    rprox["rprox reverse proxy :80<br/>longest-prefix routing"]
    subgraph uck["uckslice (compose project)"]
      front["uckslice (nginx)<br/>/ to web, /api to api"]
      web["web<br/>SvelteKit 3 + truss-ui<br/>plate view, G-code preview,<br/>profile editor, job queue"]
      api["api (FastAPI)<br/>job queue, profile compose,<br/>encrypted OctoPrint keys"]
      orca["OrcaSlicer CLI (PR 8181)<br/>staggered_perimeters = brick layers"]
      data[("/data volume<br/>SQLite, jobs, G-code,<br/>profile overrides")]
      profiles[["profiles/<br/>printer x nozzle x filament<br/>+ brick overlay"]]
    end
    subgraph octo["existing OctoPrint stack"]
      e5["ender5 OctoPrint"]
      a350["a350 OctoPrint"]
    end
  end
  ender["Ender 5"]
  snap["Snapmaker A350"]

  user -->|"/ (uckslice)"| rprox
  user -.->|"/ender5, /a350 (links in the UI nav)"| rprox
  rprox -->|"/"| front
  rprox -->|"/ender5"| e5
  rprox -->|"/a350"| a350
  front --> web
  front -->|"/api"| api
  api --> orca
  api --- data
  api --- profiles
  api ==>|"POST /api/files/local<br/>select=true, print=false<br/>X-Api-Key per printer"| e5
  api ==>|"same"| a350
  e5 --- ender
  a350 --- snap
```

Static render: [docs/architecture.png](docs/architecture.png) (source: `docs/architecture.mmd`).

**Flow:** pick a printer, nozzle (0.2/0.4/0.6/0.8) and filament, place the model on the plate,
optionally enable brick layers, and slice. The API composes the layered profile, runs the
OrcaSlicer CLI, and stores the G-code. Review it in the layer preview, then send it. The API
uploads it to that printer's OctoPrint and selects it; you start the print on OctoPrint.
The UI nav links to both OctoPrint instances.

## Repository layout

| Path | What |
|---|---|
| `web/` | SvelteKit 3 UI with `@ruckc/truss-ui` |
| `api/` | FastAPI backend, Orca engine adapter, OctoPrint client, tests |
| `profiles/` | Layered printer, nozzle and filament profiles; `compose.py`, `validate.py` |
| `engine/orca/` | Multi-stage Dockerfile that builds OrcaSlicer with brick layers; test slice script |
| `deploy/pi/` | Copy of the Pi compose file (source of truth is `/home/ruckc/compose.yaml`) |
| `.github/workflows/` | `orca-engine` (rebuilt only when the Orca pin changes) and `app-images` |

## Images

Built by GitHub Actions, multi-arch (amd64 and arm64), published publicly to ghcr.io:
`ghcr.io/ruckc/uckslice-orca` (engine, built natively per architecture),
`ghcr.io/ruckc/uckslice-api` (on top of the engine image) and `ghcr.io/ruckc/uckslice-web`.

## Deploy (Pi, root path behind rprox)

uckslice is part of the Pi's single compose project (`/home/ruckc/compose.yaml`, project `ruckc`;
a copy is kept in `deploy/pi/compose.yaml`) next to `rprox`, `ender5` and `a350`. The `uckslice`
profile adds `uckslice-api`, `uckslice-web` and an nginx front named `uckslice`; `rprox` routes
`/` to it (longest-prefix, so `/ender5` and `/a350` still win). The API reaches OctoPrint
directly at `http://ender5` and `http://a350` on the `octoprint` network.

```sh
P="--profile ender5 --profile a350 --profile uckslice"
docker compose $P pull uckslice-api uckslice-web
docker compose $P up -d uckslice-api uckslice-web uckslice
# rprox config changes need an explicit recreate (and --no-build, its pull_policy is build):
docker compose $P up -d --no-build --force-recreate --no-deps reverse-proxy
```

**Authentication is mandatory** and the api will not start without it: set `UCKSLICE_PUBLIC_URL` (https, a public
domain name), `UCKSLICE_SESSION_SECRET` and at least one OIDC provider (Google first) in the compose `.env`; see
[docs/auth.md](docs/auth.md). Then open `UCKSLICE_PUBLIC_URL`, sign in, and set each printer's OctoPrint API key
(`PUT /api/printers/{id}`); keys are stored encrypted.

## Custom settings and derived profiles

The Slice page has a Cura-style **Custom settings** panel (search, Orca's category tree, Basic/Advanced/Expert visibility,
modified markers with per-setting reset) generated from `profiles/settings_catalog.json`; the same panel is available in the
profile fragment editor ("Settings panel"). Per-job overrides go to `POST /api/jobs` as the JSON field `overrides` and are
validated against the catalog and `profiles/validate.py`. **Derived profiles** (`/profiles/derived`, `/api/derived-profiles`)
save a named delta on top of a parent profile, e.g. "Tree support" or "Strong"; see `profiles/README.md` for the catalog
generator, the API and the example templates in `profiles/derived_templates/`.

## Brick layers

Uses OrcaSlicer's `staggered_perimeters` from the open upstream PR #8181, pinned in
`engine/orca/Dockerfile` (with a small patch). It staggers perimeters only; infill is not
staggered. The setting is experimental. A newer patent (ADDMAN, 2020) is contested, so the
option is off by default.

## Status

Verified: the full API slice (upload, brick layers on, G-code out) in Docker on amd64, and
multi-arch image builds. Not yet verified: deployment on the Pi, uploads to a real OctoPrint,
the A350 profile, nozzles other than 0.4, and any real print. The Ender 5 probe offset in
firmware is still a placeholder. Work is tracked in GitHub issues.
