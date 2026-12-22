# Calibration benchmarks

Benchmarks are test prints that tune a printer for a nozzle and filament. Each one is a model in the catalog's
**Calibration** folder, added at startup with the default sweep (`UCKSLICE_SEED_BENCHMARKS=0` skips it). The models are
printer-neutral, centered on the origin: one per benchmark. They are uckslice's own: the folder and its models can't be
renamed, moved, re-tagged or deleted, nothing else can be put in the folder (403), and the print log on them works as
usual. Open one in the slicer (`/models/<id>/slice`): instead of custom settings it shows the sweep (start, end,
step), and the plate shows what a run would slice for the chosen printer and values (`POST /api/benchmarks/{key}/preview`);
the first layer is generated for that printer's bed. The plate starts it at the bed's center; you can move it and turn
it about Z (tilting and scaling are locked, because sections are by height; the first layer can't move at all, it
spans the bed), and the run is sliced exactly there. Every run is a G-code version of the benchmark's one catalog
model; its parameters and placement are on the job. A benchmark run is a normal slice job: send it to uckprint, print it, then on its model page mark the
best section (e.g. the 215 °C block). The **Calibrate** page (`/calibrate`) links each benchmark to its model and shows the latest result per printer, nozzle, filament and benchmark.
Code: `api/uckslice/benchmarks.py` (models, sweep), `api/uckslice/calibration.py` (API); schema: migration
`0005_benchmarks.sql`, `0006_benchmark_models.sql` (`models.benchmark`), `0007_job_placed.sql`, `0008_locked_folders.sql`.

## The benchmarks

| Benchmark | Model | Varies | Pick |
|---|---|---|---|
| First layer | five single-layer 30 mm squares: four corners (25 mm in) and the center of that printer's bed | nothing | verdict + notes (which square was off) |
| Temperature tower | 10 mm blocks, each with a 45° overhang; a groove marks each boundary | nozzle temperature per block (M104), default 225→195 °C for PLA | best block |
| Flow rate | a row of 15 mm pads, a tab on the first one | extrusion per pad, default −20…+20 % | best top surface; new flow ratio = current × (1 + pick/100) |
| Pressure advance | hollow 60 mm square tower (1 wall, no infill or top) | Marlin `M900 K` every 2 mm, default 0…0.1 | sharpest corners |
| Retraction | two 6 mm pillars 38 mm apart | retraction length every 2 mm, default 0.2…2.0 mm | shortest without strings |
| 20 mm cube | cube | nothing | verdict + measured X/Y/Z in notes |
| Fit tolerance | 16 mm frames with a 10 mm hole, and loose pegs 1 mm taller per step | peg clearance, default 0.1…0.5 mm | smallest clearance that fits |
| #3DBenchy | the official single-part #3DBenchy (CreativeTools, CC0 1.0, public domain) | nothing | verdict + notes per feature (hull, bridge, chimney, deck, name plate, cargo box) |

The job page lists which part of the print got which value. Start, end and step are adjustable within limits (at
most 20 sections; 15 temperature blocks; 11 flow pads that also fit the bed).

#3DBenchy is the unmodified official STL, pinned by commit and sha256 and downloaded into the API image at build time
(`/app/assets/3DBenchy.stl`, `UCKSLICE_BENCHY_STL`); without the file the benchmark isn't offered (503 if asked for).

## How the sweep is applied

OrcaSlicer's own calibration tests set values per layer from its GUI; the CLI uckslice runs can't, and its tower models
are too tall to use uncut (the temperature tower is 370 mm). So uckslice generates each model itself (closed meshes
written as STL, centered on the printer's bed) and edits the sliced G-code:

- **Per height** (temperature, pressure advance): after Orca's `;Z:` marker of the first layer in a new section it
  inserts `M104 S…` or `M900 K…`. The temperature tower's first block comes from the profile: the run overrides
  `nozzle_temperature` and `nozzle_temperature_initial_layer` with the start value. Pressure advance turns Orca's own
  `enable_pressure_advance` off so nothing else sets K.
- **Retraction**: each retract (`G1 E-…` without a move) and the following unretract get the section's length. The
  run turns off `wipe` and retract-on-layer-change so every retraction is a plain one. The start G-code is untouched.
- **Flow**: every extruding move after the first layer change is scaled by its pad's factor; the pad is found from the
  move's X position within the pads' extent (no skirt or brim, so only pads print).

Edits need relative extrusion (`M83`, set by the base machine profile); a run fails clearly otherwise. The edited
G-code is what the catalog hashes and what goes to uckprint.

Verified with the real engine image: all seven benchmarks slice on both printers; the temperature tower gets one
M104 per block, pressure advance one M900 per section, retraction 0.2–2.0 mm by height, and the flow pads measure
exactly 0.80–1.20 × extrusion per mm.

**Firmware:** pressure advance needs Marlin with `LIN_ADVANCE`; without it M900 is ignored and every section looks the
same.

## Placement

Orca's CLI arranges every model it is given: it moves it to the bed's center and may turn it. Runs are therefore
sliced with `--arrange 0 --orient 0` (jobs `placed`), from a copy placed in bed coordinates, while the catalog keeps
the origin-centered model. The flow sweep follows the turn: a move's pad is found along the pads' direction. Checked
with the real engine: a cube placed at (60, 70) prints there, and flow pads turned 90° scale exactly 0.80 to 1.20 per
pad along Y.

## Results

- Prints of a benchmark job are logged like any print (from uckprint's events, or by hand). On the model page the
  Prints table has a **Best** column listing that run's sections; the choice is stored as `prints.pick`.
- `GET /api/benchmarks/results` (and the Calibrate page) gives, per printer, nozzle, filament and benchmark: the
  number of prints, the latest one, and the latest result (pick or verdict).
- Applying a result to the profiles (e.g. the filament temperature) is still by hand: edit the profile or save a
  derived profile.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/benchmarks/{printer}/{nozzle}/{filament}` | the benchmarks, with parameters, the defaults for that combination and `model_id` (the catalog model to open in the slicer) and `movable` |
| POST | `/api/benchmarks/{key}/jobs` | `{printer, nozzle, filament, params?, placement?}`: `placement` is `{x?, y?, rot_z}` (the footprint's center on the bed in mm, default the bed's center; turn about Z in degrees; 422 if it doesn't fit). Generate the mesh for that printer and queue its slice as a version of the benchmark's catalog model (`placement` is ignored for the first layer); returns the job with `benchmark.sections` |
| POST | `/api/benchmarks/{key}/preview` | `{printer, nozzle, filament, params?}`: the STL a run would slice (origin-centered); nothing is cataloged or queued |
| GET | `/api/benchmarks/results` | results as above |
| PATCH | `/api/prints/{id}` | `{pick}`: one of the run's section values (422 otherwise) |

MCP: `list_benchmarks`, `run_benchmark`, `calibration_results`; `record_print_result` takes `pick`.
