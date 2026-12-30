# uckslice profiles

Layered OrcaSlicer-format profiles (issues #3, #4, #5). Fragments are partial Orca
`machine` / `process` / `filament` JSON files; `compose.py` flattens one choice per layer
into complete profiles that the Orca CLI can load (`--load-settings "m.json;p.json" --load-filaments f.json`).
Orca's own `inherits` is not used: layering is done by the composer, so each combination
is explicit and pinned in this repo.

Option keys were taken from Orca's `src/libslic3r/PrintConfig.cpp` (commit
`3e1f6ede9d0d47782dad62a3fa090af1f7c844cc`, list in `known_keys.txt`) and from the bundled
Creality profiles in `resources/profiles/Creality`. Re-extract `known_keys.txt` when the engine pin changes.

## Layers (later wins)

| Type | Order |
|------|-------|
| machine  | `base/machine.json` < `printers/<p>/machine.json` < `nozzles/<n>/machine.json` |
| process  | `base/process.json` (brick layers on) < `printers/<p>/process.json` < `nozzles/<n>/process.json` < `overlays/no_brick_layers.json` when brick layers are off < the filament's `_process` |
| filament | `base/filament.json` < `filaments/<f>.json` < optional `printers/<p>/filaments/<f>.json` |

Printers: `ender5`, `a350`. Nozzles: `0.2 0.4 0.6 0.8`. Filaments: `pla petg abs asa`.
Keys starting with `_` are repo-only metadata (`_status`, `_limits`, `_source`, notes); they are stripped on compose.
Composed names: `uckslice <printer> <nozzle> nozzle` (machine), `... process` / `... brick process`, `<FILAMENT> @<printer> <nozzle>`;
process and filament set `compatible_printers` to the machine name.

```
python3 -I profiles/compose.py --printer ender5 --nozzle 0.4 --filament pla [--brick] --out build/
python3 -I profiles/compose.py --all --out build/
python3 -I profiles/validate.py          # exits 1 on error; warnings are informational
```

## Nozzle rule

Layer height (and first-layer height) must be <= 80% of the nozzle diameter: 0.2 -> 0.16, 0.4 -> 0.32, 0.6 -> 0.48, 0.8 -> 0.64.
Each nozzle sets `layer_height = initial_layer_print_height` (0.10/0.20/0.30/0.40), `max_layer_height` = the 80% cap,
line widths ~105-110% of the nozzle (first layer wider), and speeds scaled for the nozzle.
`validate.py` fails any composed set that breaks the cap. A UI should apply the same check to user-edited layer heights
(warn when > 80%). Only **0.4 is the baseline**; 0.2/0.6/0.8 are marked `_status: untested` and produce validator warnings.
Nothing is print-verified yet, including 0.4.

## Printers

### Ender 5 (issue #4) - Klipper, direct drive (Microswiss NG)
G-code flavor `klipper` (uckprint's `ender5-skr-mini-e3-v3` build). Values from the Marlin firmware comment on issue #4 (provisional, not tuned): bed 230x225x300 (stock 220x220),
accel 500 everywhere (cap), max speed `{500,500,5,65}`, jerk 8/8/0.3/5, junction deviation off, retraction 1.0 mm (hard max 1.5),
hotend max 275 C, bed max 125 C. `printable_area` carries a 5 mm margin on every side (5..225 x 5..220) until the probe offset is measured.
Start gcode: bed heat starts, `G28` (first, so a homing fault shows in seconds), bed wait, nozzle heat, purge line. No CR Touch is mounted yet, so Z homes on the stock Z switch
and there is no mesh; add `BED_MESH_CALIBRATE` after `G28` once the probe is on and its offset is measured. **Linear advance K is not set**:
no `M900`, `enable_pressure_advance = 0` (validator enforces this).
**TODO(issue #4):** mount the CR Touch and measure its offset (uckprint's printer.cfg `[bltouch]`), then add the mesh and revisit
printable margin and purge-line position. Also open: E steps (400 vs ~424), old hotend PID, hotend sensor type.
Hotend cap 275 C means ABS/ASA are fine, high-temp materials are not.

### Snapmaker 2.0 A350 (issue #5) - **everything UNVERIFIED**
Derived from the community PrusaSlicer bundle (forum.snapmaker.com thread 20338, post 4, 2021): Marlin flavor, 320x350 bed,
accel 1000, feedrate 300, retraction 1 mm @ 65, start gcode (`G28`, heat, prime E20), end gcode. Deviations: Z height 325 (bundle 330),
Y margin kept (`printable_area` 320x340), purge moved from Z0 to Z0.3, retraction z-hop 0. Bed/hotend caps (80 C / 275 C) are assumed
and must be confirmed. Firmware header/thumbnail comments the touchscreen may expect are **not** emitted (format unknown).
Needs a real print before any profile is trusted. The A350 filament overrides cap the bed at 80 C (ABS/ASA will likely warp; enclosure needed).

## Filaments
Baselines, flow/PA untuned; retraction inherits the printer (`filament_retract* = nil`).

| | nozzle C (first) | bed C | fan % | flow | note |
|-|-|-|-|-|-|
| PLA  | 210 (215) | 60 | 100 | 1.00 | |
| PETG | 240 (245) | 80 | 30-50 | 0.95 | stringing: tune retraction/temp |
| ABS  | 250 (255) | 100 (105) | 0-30 | 0.98 | **enclosure required**, brim, ventilation |
| ASA  | 255 (260) | 100 (105) | 0-30 | 0.98 | **enclosure required**, ventilation |

## Brick layers (on by default in `base/process.json`; `overlays/no_brick_layers.json` turns them off)
Source: OrcaSlicer PR #8181 "Brick Layers / Staggered Perimeter implementation" (state OPEN, not merged into Orca main at the pinned key list;
the engine pin must be a build that contains it). Config key: **`staggered_perimeters`** (bool, "Stagger perimeters"; GUI: Quality > walls).
Behavior from the diff: odd-numbered inset perimeters (2nd, 4th, ...) of the outermost walls are raised by half a layer height and printed after
the even ones; the PR applies its own extrusion multiplier (1.5 on layer 1, 0.5 on the layer before the last), so **no manual flow tweak is recommended**.
Preconditions enforced by the PR's GUI (and by `validate.py`): `initial_layer_print_height == layer_height`; `top_surface_line_width == outer_wall_line_width`;
`wall_generator = arachne`; `spiral_mode = 0`; adaptive layer height unsupported. The overlay also sets `wall_sequence = inner wall/outer wall`
(inner-outer-inner is disabled by the PR) and `only_one_wall_first_layer = 0` (known flow bug). Use `wall_loops >= 2` (<= 1 wall has nothing to stagger).
Known issues (alpha): hole perimeters not staggered; wall slope ignored; multi-height objects only handle the tallest.
The key name is from the PR source; confirm it against the pinned build's exported config before shipping.

## Settings catalog (issue #22)

`settings_catalog.json` is the machine-readable list of Orca settings the UI/API expose: per key `label`, `tooltip`,
`category`/`group` (Orca's page and option-group layout from `Tab.cpp`), `type` (`bool|int|float|percent|string|enum|list`),
`vector` (Orca stores it as an array), `enum` values+labels, `min`/`max`, `unit`, `default`, `scope`
(`process|filament|machine`) and `level` (`basic|advanced|expert`). Level is Orca's own `ConfigOptionDef::mode`
(comSimple -> basic, comAdvanced -> advanced, comDevelop -> expert); `ui: false` keys exist but are not on an Orca tab.

```
python3 -I profiles/gen_catalog.py              # fetches PrintConfig.cpp, Preset.cpp, Tab.cpp at ORCA_SHA from engine/orca/Dockerfile
python3 -I profiles/gen_catalog.py --src DIR    # offline, from local copies of those three files
```
Regenerate (and `known_keys.txt`) whenever the engine pin changes. Keys missing from `known_keys.txt` are dropped (recorded in
`source.dropped_not_in_known_keys`) so the catalog never offers a key `validate.py` rejects; `staggered_perimeters` is the one
allowed extension key. `api/tests/test_overrides.py` asserts every catalog key is in `known_keys.txt`.

Overrides are `{key: value}` in Orca's JSON form (`"4"`, `"15%"`, `"1"`/`"0"` for bools, `["215"]` for vectors); the API also
accepts natural JSON (`4`, `true`, `215`) and normalises it. They are checked against the catalog (type, enum, min/max)
and then `validate.py`'s rules are run on the composed result with the overrides applied.

## Derived profiles (issue #23)

A derived profile stores only a delta of overrides on top of a parent (the baked-in layered profile for a printer/nozzle/filament,
or another derived profile). Files live in `<override dir>/derived/<id>.json` (default `data_dir/profiles/derived`); baked-in
fragments are never written. Chains are limited to depth 3 (self + two ancestors); cycles are rejected. API: `/api/derived-profiles`
(list, create, get, `PUT` rename/edit/re-base, `DELETE`, `POST .../clone`, `GET .../diff`, `GET .../resolve`); select one at job
time with the `derived_profile` form field of `POST /api/jobs`, optionally with per-job `overrides` (JSON string) on top.
The job records `overrides`, `derived_profile` and the merged `effective_overrides` that were sliced.

Ready-made templates (POST bodies; **not** seeded into user data) are in `derived_templates/`:

| Template | Delta |
|---|---|
| `tree-support.json` | `enable_support=1`, `support_type=tree(auto)`, `support_style=organic` |
| `strong.json` | brick layers + `wall_loops=4`, `top_shell_layers=6`, `bottom_shell_layers=5`, `sparse_infill_density=25%` |

```
curl -X POST localhost:8080/api/derived-profiles -H 'content-type: application/json' -d @profiles/derived_templates/tree-support.json
```
