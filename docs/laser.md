# Laser jobs

uckslice makes laser G-code itself (no slicer) for printers with a laser toolhead: the Snapmaker 2.0 A350 with its
1.6 W or 10 W module. A laser job is a G-code version of a **design** in the catalog, like a slice job is of a 3D
model, and it is sent to uckprint held: it starts only when released at the machine.
Code: `api/uckslice/laser.py` (generator), `api/uckslice/laser_api.py` (API), `profiles/laser/materials.yaml`
(presets); web: the design's page, `/models/<id>` (the Laser tab). Schema: migration `0009_laser_jobs.sql` (`jobs.tool`, `jobs.laser`).

## Designs

The catalog takes laser designs next to 3D models (`kind` on a model: `mesh`, `vector` or `raster`):

- **SVG** (vector): every visible shape's outline, curves flattened to 0.05 mm, in the SVG's own units (mm, or 96 px
  per inch). Cut or line engrave: G0 to each path's start, `M3 S<power>`, G1 along it, `M5`; paths are ordered
  nearest-first; repeated per pass.
- **PNG / JPEG** (raster): scan lines `line_interval` apart, alternating direction; dark pixels burn (power follows
  darkness, or 2/4/8 shades), transparency is white. Width defaults to the image's size at its DPI (100 mm without
  one), shrunk to the work area.

Designs can't be sliced (422 from `POST /api/jobs` and MCP), and 3D models can't be lasered.

## Coordinates: the work origin

Laser G-code is relative to the **work origin** set on the machine before the job (jog the head to where the design
goes and set it as origin; set the focus there too, it has no G-code). The design's center (default) or its bottom-left
corner sits on the origin. Only the design's size is checked against the printer's laser work area
(`laser.area` in `printers.yaml`, A350: 320 × 350 mm).

## Safety

The G-code turns the laser on only for burns: `M5` before every travel and at the end; `M3` uses S (0-255) only. It
has no heater, homing or extrusion commands. uckprint (565ee4e and later) adds the machine side: jobs carry
`requirements.tool = laser` (and `laser_w` when the preset names a module), uckprint refuses them on a non-laser
toolhead (`tool_mismatch`), sends `M5` before pause and cancel G-code, at the start and after the end, polls the
enclosure door and won't start or resume with it open. Nothing has run on the real A350 yet: watch the first jobs and
test pause and cancel.

## Presets

`profiles/laser/materials.yaml`: per module power (10 W, 1.6 W) and mode (vector, raster), power %, speed (mm/min),
passes and line interval. They are **unverified** starting points: run a test on scrap first. Any value can be
overridden per job.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/laser/presets` | `{status, presets[]}` |
| POST | `/api/laser/preview` | body below: burn `segments` `[x0, y0, x1, y1, power 0-1]` from the origin (at most 40 000), `bounds`, `size_mm`, `burn_mm`, `travel_mm`, `estimated_s` (feed rates only), `area`; nothing is saved |
| POST | `/api/laser/jobs` | same body: the job (`status` done, `tool` laser, `laser` = mode, preset, params, placement, summary); send it with `POST /api/jobs/{id}/send` |

Body: `{model_id, printer, preset?, power_pct?, speed?, passes?, line_interval?, levels?, z?, anchor?
(center | bottom-left), rot_z?, scale? (vector), width_mm? (raster)}`. 422 for a printer without a laser
(`tools` in `printers.yaml`), a 3D model, an unknown preset or one for the other mode, or a design larger than the
work area. Sending a laser job to a printer without a laser is a 422 too. `GET /api/printers` lists `tools` and
`laser`; `GET /api/printers/{id}/status` adds uckprint's `toolhead` and `enclosure` (null until the printer is
connected).
