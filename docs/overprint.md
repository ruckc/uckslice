# Overprinting: a second colour printed onto a finished part

Status: **built into uckslice, not printed yet.** The checker and G-code generation are in `api/uckslice/overprint.py`,
the API in `api/uckslice/overprint_api.py`, the MCP tools in `api/uckslice/mcp/overprint_tools.py`, the web page in
`web/src/lib/model/OverprintWorkspace.svelte`. Tests: `api/tests/test_overprint.py` and `test_overprint_api.py`. See
"Using it" for the workflow.

## The question

A terrainprint tile prints in green. Water should be blue, buildings grey and roads black. The idea is to leave the
tile on the bed and print each colour onto it, one filament swap per colour. That works only if the toolhead can
reach every point of each overlay without hitting the part already on the bed. Where it can't, that piece has to be
printed on its own and glued in place.

## Verdict

**It works only where the land near each overlay is nearly flat.** Toolpath width doesn't matter. What matters is
how fast the land rises next to an overlay's edge: any land within the toolhead's reach that stands higher than the
toolhead's underside at that distance gets hit. This holds for a 2 mm river and for an 80 mm lake alike.

The flat margin needed between an overlay's edge and the foot of a slope. These are measured by the checker using the
default (estimated) toolheads. The overlay is the first layer on a valley floor.

Slope rising 5 mm:

| toolhead | 5° | 10° | 15° | 20° | 30° | 45° | 60° | 90° |
|---|---|---|---|---|---|---|---|---|
| Ender 5 as it is (duct 4 mm above the tip, 25 mm out) | 0 | 2 | 12 | 16 | 20 | 25 | 25 | 30 |
| Ender 5, part-cooling duct removed for the overlay run | 0 | 1 | 1 | 1 | 4 | 8 | 12 | 12 |
| Snapmaker A350 module | 0 | 1 | 1 | 1 | 4 | 8 | 8 | 12 |

Slope rising 20 mm:

| toolhead | 5° | 10° | 15° | 20° | 30° | 45° | 60° | 90° |
|---|---|---|---|---|---|---|---|---|
| Ender 5 as it is | 0 | 2 | 12 | 16 | 20 | 25 | 30 | 40 |
| Ender 5, duct removed | 0 | 1 | 1 | 1 | 12 | 25 | 30 | 40 |
| Snapmaker A350 module | 0 | 12 | 25 | 30 | 35 | 40 | 50 | 50 |

Margins are in mm (`>50` means more than 50 mm). The rule of thumb that follows from the tables:

- **Ender 5 as it is:** an overlay fails wherever the land rises more than about **4 mm within 25 mm** of it. That
  is an average slope of about 9° over the duct's reach.
- **Ender 5 with the duct off:** the limit becomes about **4.5 mm within 11 mm** (the heater block, about 22°) and
  **15 mm within 35 mm** (the carriage).
- **A350:** its 90 × 51 mm module has a low, wide underside, so it is the worst of the three. Its numbers are the
  least certain.
- **Steep banks:** wherever the land at an overlay's edge is steeper than the nozzle cone (about 34° for an MK8
  nozzle), the nozzle drags along the bank. It drags along a vertical-walled pocket too (see "Pockets" below).

**On real tiles (next sections) mountains mostly fail, flat towns pass.** The default tile is the Great Smoky
Mountains at 1:45,000. At 1.0× with the duct off, 85% of its water and 89% of its roads pass if the nozzle may graze
an edge by up to 0.5 mm (what uckslice allows by default); with the duct on, about half. Flat towns (Beaufort, NC;
terrainprint's Augusta sample) pass nearly everywhere on both printers. Towns in narrow valleys (Gatlinburg) fail.

**So the checker decides piece by piece:** overprint the pieces that pass, glue the rest (`allow_partial`).

## Using it

1. **The model.** A 3MF holding ONE object whose parts are the colours at their true positions: terrainprint's
   overprint export (parts `land`, `water`, `roads`, `buildings`; absent kinds left out; water and roads a 0.6 mm film
   on the land surface; colours as 3MF basematerials; part names and extruder numbers in print order in
   `Metadata/model_settings.config`). Upload it like any model (web, or MCP `upload_model`). Any multi-part 3MF in the
   same layout works; `overprint.read_parts()` reads the parts, their extruders (the default print order) and colours.
2. **The plan.** A filament per part, in print order, the base first. On a model with two or more parts the web shows
   an **Overprint** tab: printer (the Ender 5 or the A350, the two with toolhead dimensions), nozzle, the Ender 5's
   duct on or off, a filament per part (up/down to reorder, a switch to leave a part out), and "leave out pieces that
   collide".
3. **The check** (`POST /api/overprint/check`, MCP `check_overprint`; the web runs it as the plan changes). Body:
   `{model_id, printer, nozzle, colours: [{part, filament}], toolhead: {duct}, allow_partial, graze_mm}`. For each
   colour after the first, every connected piece of the part is checked against what the colours before it leave on
   the bed, at its first layer (the underside plus one layer, the outline inset by half a line width), on a 0.4 mm
   grid. Returns per colour `ok`, `min_clearance_mm`, `pieces`, `failing_pieces`, `grazing_pieces`, and the colliding
   regions `{part, piece, x/y box, worst_mm, solid}`; plus `map`, a top-down PNG (data URL) with its legend: grey
   land, green clears, cyan grazes, other colours by the toolhead solid that hits. Nothing is saved.
   - `graze_mm` (default 0.5, 0 = strict): the nozzle (cone or hex, not the heater block, duct or carriage) touching
     printed plastic by up to this much at an edge is a graze, not a collision. At the overlay's first layer the hot
     tip smears a fraction of a millimetre off a bank or a neighbouring film. terrainprint's exports graze along most
     film edges, even on flat towns (see below): a strict check refuses nearly everything.
   - `allow_partial`: the pieces that collide are left out (one lake, one building, not the whole colour), and the
     later colours are checked against what is really printed. Print those pieces separately and glue them in place.
4. **The job** (`POST /api/overprint/jobs`, MCP `create_overprint_job`). The same check; refused (422, with the
   regions) when a colour collides and `allow_partial` is off. Otherwise a slice job is queued:
   - the kept parts are written as one object (`write_3mf`), centred on the bed and standing on it, and sliced once by
     OrcaSlicer with one filament profile per extruder slot (`--load-filaments "a.json;b.json;…"`) and
     `interface_shells` on (only for this slice);
   - `make_phased_program` turns the interleaved slice into colour phases and checks every colour again, this time
     from the G-code (0.25 mm grid), lifting travels over the part. The G-code check is the finer one and can find
     collisions the mesh check passed (on terrainprint's augusta export: buildings by 0.8 mm where the mesh check saw
     at most 0.5). A colour that collides there fails the job; with `allow_partial` the pieces under the colliding
     regions are left out and the parts sliced again (at most twice more);
   - the job is a normal FDM job: `filament` is the first colour's (uckprint's readiness check), the colour plan is
     in `job.overprint` (`{colours, toolhead, allow_partial, graze_mm, dropped, skipped_parts, check, phases, swaps}`,
     migration `0014_overprint.sql`), shown in the job panel. Send and print it like any other job.
5. **At the printer.** After each colour the printer lifts above the part, parks (Ender 5: X/Y 235, the back right
   corner where it homes) and pauses:

   ```
   ; OVERPRINT_SWAP water PLA_blue
   FILAMENT_SWAP COLOR=water-PLA_blue
   ```

   `FILAMENT_SWAP` is uckprint's swap command (uckprint 0.7.0); COLOR is the part and the filament with anything
   outside `[A-Za-z0-9_-]` turned into `-`. uckprint pauses the job (its `pause_resume` keeps the position; no `M600`,
   no `SAVE_GCODE_STATE`), shows `filament_swap {color, index, count}` on the job and the printer, and allows
   **extrude** while paused, for unloading, loading and purging; moving and homing stay refused. uckslice shows "Load
   <color> (swap i of n)" on the printer card with Resume as the primary action, keeps the printer page's Extrude,
   Retract and Unload usable during the swap, and sends a "filament swap" push notification. Don't home, don't move
   the part. uckprint refuses `FILAMENT_SWAP` on the Ender 5 until its macros are deployed.

The profiles carry what the slice needs for every job, so a single-colour slice is unchanged:
`change_filament_gcode = "; OVERPRINT_TOOLCHANGE [next_extruder]"` (base machine), `retract_length_toolchange` = the
printer's normal retraction (Orca's default is 10 mm), and `filament_is_support = ["0"]` (base filament);
`profiles/validate.py` checks all three. With the real engine, single-colour slices of the Ender 5 and A350 profiles
are byte-identical before and after, apart from the timestamp and those keys in the config block.

## Real tiles

Tiles built with terrainprint's own pipeline: its `Builder` run under Node from the unmodified source, USGS 3DEP
elevation, OpenStreetMap features, 200 mm wide, 0.5 mm surface spacing, water and streams in insert mode, streets in
inlay mode, buildings separate. Every tile and figure here was rebuilt with terrainprint `main` at 026ab81, which
includes 926ae20: before it, USGS elevation was stretched north to south and creeks did not follow their valleys.
The tiles predate terrainprint's overprint export (next section), so they were turned into the overprint variant
here:

- each pocket filled to the surface;
- water and roads become a 0.6 mm film on the surface;
- buildings stand on the ground with no socket.

The checks run at 0.25 mm cells, in print order: water onto the land, roads onto land and water, buildings onto all
of it. Each overlay cell's first layer is checked against the envelope of what is already there. Scripts:
`docs/overprint/build.mts` (Node, builds a tile) and `docs/overprint/analyse.py` (checks and maps).

| tile | where | width | relief at 1.0× / 1.5× |
|---|---|---|---|
| smokies | the default area, Great Smoky Mountains (35.653, −83.815) | 9 km (1:45,000) | 21 / 30 mm |
| gatlinburg | Gatlinburg, TN, a town in a narrow valley (35.714, −83.510) | 3 km (1:15,000) | 27 / 40 mm |
| beaufort | Beaufort, NC, a flat coastal town (34.718, −76.664) | 3 km (1:15,000) | 3 / 3 mm |

The table gives the share that passes. The figure in brackets also counts cells where only the nozzle grazes an edge
by up to 0.5 mm; a small chamfer in the export would cure those (see "Pockets"). Road shares are by area, which tracks
length because a road keeps its width. Buildings are counted as whole buildings passed out of all. terrainprint keeps
buildings under 3 mm inside the land, so few are separate at these scales, and the Smokies tile has none. The last
column is the minimum clearance over all overlays, in mm; negative means a collision that deep.

| tile | toolhead | water | roads | buildings (whole) | min clearance |
|---|---|---|---|---|---|
| beaufort-1.0 | Ender 5 NG, duct on | 96% (99%) | 86% (100%) | 1/1, area 72% (100%) | -0.7 |
| beaufort-1.0 | Ender 5 NG, duct off | 96% (99%) | 86% (100%) | 1/1, area 72% (100%) | -0.7 |
| beaufort-1.0 | A350 module | 96% (99%) | 86% (100%) | 1/1, area 71% (100%) | -0.7 |
| beaufort-1.5 | Ender 5 NG, duct on | 96% (99%) | 86% (99%) | 1/1, area 72% (100%) | -0.9 |
| beaufort-1.5 | Ender 5 NG, duct off | 96% (99%) | 86% (99%) | 1/1, area 72% (100%) | -0.9 |
| beaufort-1.5 | A350 module | 96% (99%) | 85% (99%) | 1/1, area 68% (100%) | -0.9 |
| gatlinburg-1.0 | Ender 5 NG, duct on | 0% (0%) | 3% (17%) | 0/9, area 2% (4%) | -11.7 |
| gatlinburg-1.0 | Ender 5 NG, duct off | 0% (18%) | 12% (58%) | 0/9, area 16% (52%) | -7.7 |
| gatlinburg-1.0 | A350 module | 0% (1%) | 3% (19%) | 0/9, area 0% (1%) | -12.2 |
| gatlinburg-1.5 | Ender 5 NG, duct on | 0% (0%) | 1% (8%) | 0/9, area 0% (2%) | -19.7 |
| gatlinburg-1.5 | Ender 5 NG, duct off | 0% (1%) | 4% (19%) | 0/9, area 3% (13%) | -13.5 |
| gatlinburg-1.5 | A350 module | 0% (0%) | 1% (8%) | 0/9, area 0% (0%) | -21.3 |
| smokies-1.0 | Ender 5 NG, duct on | 0% (47%) | 22% (53%) | – | -9.1 |
| smokies-1.0 | Ender 5 NG, duct off | 1% (85%) | 38% (89%) | – | -4.3 |
| smokies-1.0 | A350 module | 0% (55%) | 24% (56%) | – | -7.6 |
| smokies-1.5 | Ender 5 NG, duct on | 0% (7%) | 5% (10%) | – | -15.7 |
| smokies-1.5 | Ender 5 NG, duct off | 0% (46%) | 20% (57%) | – | -8.5 |
| smokies-1.5 | A350 module | 0% (11%) | 9% (22%) | – | -14.5 |

The maps are in `docs/overprint/<tile>-<toolhead>.png`:

- **Colours:** green = can overprint, cyan = the nozzle grazes an edge by up to 0.5 mm, other colours = must
  be glued, coloured by the toolhead part that hits.
- **Toolheads:** `ender5-duct`, `ender5-noduct`, `a350`.
- **Tiles:** `smokies-1.0`, `smokies-1.5`, `gatlinburg-1.0`, `gatlinburg-1.5`, `beaufort-1.0`, `beaufort-1.5`.

For example, [Smokies 1.0×, duct off](overprint/smokies-1.0-ender5-noduct.png) and
[Beaufort 1.0×, duct on](overprint/beaufort-1.0-ender5-duct.png).

Reading the maps:

- **Flat ground passes with any toolhead.** What remains in Beaufort is the nozzle grazing raised buildings (the small
  ones joined to the land) and the bank where land meets water. Both are curable with chamfers, or by printing
  buildings last.
- **On hills the nozzle cone is the most common culprit.** A film that follows a slope steeper than the cone (about 34°)
  has land above the nozzle on its uphill side. Next come the heater block and duct, wherever a valley wall rises
  within their reach.
- **Creeks graze along their whole length.** Since terrainprint runs creeks along the valley floors (926ae20), almost
  no creek passes the strict check: both banks rise right at the film's edge. Allowing a 0.5 mm graze brings the
  Smokies' water from 1% to 85% (duct off). The previous, stretched elevation put many creeks on hillsides instead,
  which is why its strict figures were higher (28%) and its graze figures lower (79%).
- **The A350 module does about as well as the Ender 5 with its duct on,** that is, poorly on hills. Its estimated
  underside is low and wide.
- **Exaggeration matters most.** Going from 1.0× to 1.5× roughly halves what passes on the Smokies tile.
- **Gatlinburg fails at either exaggeration.** At 1:15,000 a valley town gets the same vertical scale per millimetre
  of map as a much steeper landscape.
- **Every piece that fails anywhere has to be glued whole, or split.** So whole-piece pass rates are lower than the
  area shares.

## terrainprint's overprint export

Three real exports (150 mm tiles at 1.0×, corrected elevation) from terrainprint: a flat town (augusta), hills
(townsend) and a gorge (savage). A reduced copy of the first (a 24 mm window, all four parts, the same layout) is the
test fixture `api/tests/fixtures/overprint-sample.3mf`.

- **OrcaSlicer reads them.** The production engine (OrcaSlicer 2.3.2-dev) slices them as they are, with four
  filaments: four parts at their true Z (on augusta the water's first layer prints at 3.2 mm, on land 3.0 mm high),
  one tool per part in the file's extruder order. Kept at the file's own coordinates (`--arrange 0`, the tile at X/Y 0
  to 150) Orca refused them ("no object is fully inside the print volume"); arranged, they slice. uckslice re-centres
  the parts on the bed before slicing, so this doesn't matter here.
- **The parts are clean.** Every overlay's underside lies on the land surface (median difference 0.00 mm; at most
  1.2% of cells more than 0.1 mm below it, on townsend's water). Buildings are separate pieces (998 on augusta).
- **Phased G-code, end to end** (read_parts, write_3mf, Orca, make_phased_program, Ender 5): 3 swaps each. The G-code
  check agrees with the mesh check: on augusta every collision is the nozzle cone by at most 0.43 mm on water and
  roads and 0.8 mm on buildings (with or without the duct); on townsend the duct (4.6 mm) with it on, the heater block
  (1.7 mm) with it off.

Share of each colour's first-layer positions the toolhead clears; in brackets with grazes of up to 0.5 mm allowed.
Print order land, water, roads, buildings; each colour checked against everything before it.

| export | toolhead | water | roads | buildings |
|---|---|---|---|---|
| augusta | Ender 5 NG, duct on | 81% (100%) | 96% (100%) | 47% (99%) |
| augusta | Ender 5 NG, duct off | 81% (100%) | 96% (100%) | 47% (99%) |
| augusta | A350 module | 81% (100%) | 96% (100%) | 46% (99%) |
| townsend | Ender 5 NG, duct on | 0% (49%) | 38% (56%) | 10% (50%) |
| townsend | Ender 5 NG, duct off | 1% (94%) | 58% (90%) | 28% (94%) |
| townsend | A350 module | 1% (89%) | 45% (71%) | 14% (64%) |
| savage | Ender 5 NG, duct on | 0% (65%) | 91% (100%) | 27% (100%) |
| savage | Ender 5 NG, duct off | 0% (74%) | 91% (100%) | 27% (100%) |
| savage | A350 module | 0% (66%) | 91% (100%) | 18% (100%) |

- **Flat towns pass** once grazes are allowed. Strictly, every water piece and half the buildings fail by a few
  tenths of a millimetre: the nozzle cone grazes a raised neighbour (a road film beside a building, a bank beside
  the water).
- **Hills need the duct off.** On townsend the duct decides: 49 to 56% with it on, about 90% with it off.
- **The gorge fails for water,** as expected: about 70% at best, and the failures are the river itself. Its roads
  and buildings, up on the rim, pass.

### Buildings: every one separate, and buildings on slopes

terrainprint keeps buildings narrower than 3 mm inside the land, as raised blocks of the land colour; only wider ones
are separate parts. For overprinting, every building should be its own part (the grey colour): in its own colour
phase a building doesn't collide with other buildings, because a phase prints all its pieces layer by layer, while a
block joined to the land stands beside the roads and water as a hill does. Built both ways at 1.0× (every building
wider than 0.8 mm separate, `buildings.minSeparateMm` 0.8):

| tile | toolhead | roads, buildings joined | roads, buildings separate | buildings passed (separate) |
|---|---|---|---|---|
| beaufort-1.0 | Ender 5 NG, duct on | 86% (100%) | 93% (100%) | 24/66, area 30% (79%) |
| gatlinburg-1.0 | Ender 5 NG, duct off | 12% (58%) | 15% (60%) | 18/158, area 18% (59%) |

The denser and taller the buildings, the larger the gain: a tall block joined to the land is a hill to the duct. The
overprint export now separates buildings down to about 0.8 mm.

Buildings on sloped ground still graze: the land uphill stands above the building's first layer, within the nozzle
cone's reach. A building's footprint cut level into the slope (a terrace as wide as the building plus about 1 mm)
would cure it; so does allowing grazes.

## How it works

### One slice, colour phases

The obvious approaches to G-code fail in OrcaSlicer (see "Orca experiments"). One works: slice base and overlays
together as one object, one part per colour, with each part assigned its own filament.

1. Build a 3MF holding one object whose parts are land, water, roads and buildings at their true positions
   (`write_3mf`). terrainprint already produces each part "as it sits in the finished model" (`Part.placed`).
2. Orca slices it on one layer grid and interleaves the colours per layer, with a tool change wherever two colours
   share a layer. The machine profile must emit only a marker at a tool change: `change_filament_gcode =
   "; OVERPRINT_TOOLCHANGE [next_extruder]"` and `retract_length_toolchange` = the normal retraction.
   `interface_shells = 1` gives the land a solid top under each overlay. The base must still look finished where its
   overlay fails and the overlay is glued on instead.
3. `make_phased_program()` reorders the program into phases: all of colour 1, one swap, all of colour 2, and so on.
   - Each overlay layer still lands exactly on the terrace the base left at that height, just later. Because the layer
     grid is shared, a non-flat underside needs no special handling.
   - At a swap it lifts above the whole part, parks, and sends `FILAMENT_SWAP COLOR=<part>-<filament>` after a
     `; OVERPRINT_SWAP <part> <filament>` comment (see "Using it").
   - It builds a height map of everything printed so far from the G-code itself, and checks every extrusion of the new
     phase against it.
   - It lifts every travel move that would cross the part.
   - It undoes the tool-change retraction where two chunks of one colour now follow each other.
   - It drops Orca's `M104 … T1` and the `T0` in the header. Klipper rejects tool numbers on a printer with one
     extruder, which also breaks Orca's own interleaved output on the Ender 5.
4. If a phase's report isn't `ok`, that colour can't go onto this part with this toolhead. The report names the
   region, the Z range, the G-code lines and the solid that hits.

Tried with the real engine (`enzarb.io/uckslice-api`, OrcaSlicer 2.3.2-dev, the composed Ender 5 profile). The test
tile was a valley with a lake, sliced as one object with two parts.

| tile | interleaved slice | phased program |
|---|---|---|
| a ridge rising to 10 mm right beside the lake | 6 tool changes (one per lake layer) | **collides**: duct by 1.8 mm; heater block by 0.9 mm with the duct off |
| gentle 3.4° banks | 4 tool changes | **OK**, 1 swap; 10 travels lifted over the part |

Filament use matches the interleaved slice, plus about 1 mm per stitched chunk, which is the retraction that a swap
would otherwise have primed back.

### One job, not two

Print all phases in **one job**, with the swaps as pauses inside it.

- **Z keeps its reference.** The Ender 5's bed is held only by its Z motor. Klipper's `[idle_timeout]` (1800 s in
  uckprint's `printer.cfg`) turns the motors off after 30 idle minutes, and then the bed can sink and the position is
  lost. Each swap has to finish well within that time, or the swap macro must raise the timeout.
- **No re-homing and no probing.** The second run of a separate job would need start G-code that doesn't home Z or
  probe over the part. Today `G28` homes Z on the stock switch with the nozzle at X 235, off the bed, which happens to
  be safe. Once the CR Touch is mounted, `safe_z_home` moves to the bed centre, so a probe would land on the part, and
  `BED_MESH_CALIBRATE` would probe across it.
- **The bed stays hot.** That keeps the base stuck down and its surface warm.
- **No second purge line.** A purge line over the part would ruin it. The purge after loading falls at the park
  position.

If separate jobs are ever needed, the overlay job's start G-code must:

1. Heat the bed and nozzle with no `G28` (Z kept), or home X/Y only (`G28 X Y`, with the nozzle above the part's top
   plus clearance).
2. Skip the mesh.
3. Purge only at the park corner.
4. Go to `max part height + 3 mm` before any XY move.

`Envelope.safe_z()` gives that height. `shift_z()` and `printed_height()` cover the narrow case of a flat-bottomed
overlay sliced on its own.

### Printer side

uckprint (0.7.0) defines the swap: `FILAMENT_SWAP COLOR=<name>` pauses the job, `job.filament_swap {color, index,
count}` says what to load, a `job.filament_swap` event announces it, and the printer's `extrude` action works while
paused. Klipper keeps the steppers on while paused, but its `[idle_timeout]` (1800 s in uckprint's `printer.cfg`)
turns them off after 30 idle minutes, and then the Ender 5's bed can sink and Z is lost: each swap has to finish
well within that time, or the swap macro must raise the timeout. The Ender 5's macros are pending deployment; until
then uckprint refuses `FILAMENT_SWAP` there. The same line is used on the A350; how its Snapmaker firmware is driven
for it is uckprint's side.

## A longer nozzle or a lower duct

Same tiles and checks, Ender 5 NG variants. "Nozzle +3 mm" raises everything above the nozzle cone by 3 mm, duct
included: block underside 7.5 mm, duct 7 mm. "Low duct" keeps the nozzle and puts the duct's lowest point at 7 mm,
20 mm out. Both are hypothetical.

| tile | toolhead | water | roads | min clearance |
|---|---|---|---|---|
| beaufort-1.0 | Ender 5 NG, duct off | 96% (99%) | 86% (100%) | -0.7 |
| beaufort-1.0 | Ender 5 NG, nozzle +3 mm | 96% (99%) | 86% (100%) | -0.7 |
| beaufort-1.0 | Ender 5 NG, low duct (7 mm) | 96% (99%) | 86% (100%) | -0.7 |
| beaufort-1.5 | Ender 5 NG, duct off | 96% (99%) | 86% (99%) | -0.9 |
| beaufort-1.5 | Ender 5 NG, nozzle +3 mm | 96% (99%) | 86% (99%) | -0.9 |
| beaufort-1.5 | Ender 5 NG, low duct (7 mm) | 96% (99%) | 86% (99%) | -0.9 |
| gatlinburg-1.0 | Ender 5 NG, duct off | 0% (18%) | 12% (58%) | -7.7 |
| gatlinburg-1.0 | Ender 5 NG, nozzle +3 mm | 0% (8%) | 7% (41%) | -8.7 |
| gatlinburg-1.0 | Ender 5 NG, low duct (7 mm) | 0% (9%) | 10% (47%) | -7.7 |
| gatlinburg-1.5 | Ender 5 NG, duct off | 0% (1%) | 4% (19%) | -13.5 |
| gatlinburg-1.5 | Ender 5 NG, nozzle +3 mm | 0% (1%) | 2% (13%) | -16.7 |
| gatlinburg-1.5 | Ender 5 NG, low duct (7 mm) | 0% (1%) | 3% (14%) | -14.9 |
| smokies-1.0 | Ender 5 NG, duct off | 1% (85%) | 38% (89%) | -4.3 |
| smokies-1.0 | Ender 5 NG, nozzle +3 mm | 1% (81%) | 31% (79%) | -6.1 |
| smokies-1.0 | Ender 5 NG, low duct (7 mm) | 1% (82%) | 34% (83%) | -4.8 |
| smokies-1.5 | Ender 5 NG, duct off | 0% (46%) | 20% (57%) | -8.5 |
| smokies-1.5 | Ender 5 NG, nozzle +3 mm | 0% (44%) | 17% (50%) | -12.7 |
| smokies-1.5 | Ender 5 NG, low duct (7 mm) | 0% (42%) | 19% (52%) | -10.8 |

The flat margin needed beside a slope (mm, as in the verdict tables), for the Ender 5 NG.

Slope rising 5 mm:

| toolhead | 5° | 10° | 15° | 20° | 30° | 45° | 60° | 90° |
|---|---|---|---|---|---|---|---|---|
| as it is | 0 | 2 | 12 | 16 | 20 | 25 | 25 | 30 |
| nozzle +3 mm | 0 | 1 | 1 | 1 | 2 | 4 | 4 | 8 |
| low duct (7 mm) | 0 | 1 | 1 | 1 | 4 | 8 | 12 | 12 |
| low duct + nozzle +3 mm | 0 | 1 | 1 | 1 | 2 | 4 | 4 | 8 |
| duct off | 0 | 1 | 1 | 1 | 4 | 8 | 12 | 12 |

Slope rising 20 mm:

| toolhead | 5° | 10° | 15° | 20° | 30° | 45° | 60° | 90° |
|---|---|---|---|---|---|---|---|---|
| as it is | 0 | 2 | 12 | 16 | 20 | 25 | 30 | 40 |
| nozzle +3 mm | 0 | 1 | 1 | 8 | 16 | 20 | 25 | 40 |
| low duct (7 mm) | 0 | 1 | 1 | 1 | 12 | 25 | 30 | 40 |
| low duct + nozzle +3 mm | 0 | 1 | 1 | 1 | 4 | 20 | 25 | 40 |
| duct off | 0 | 1 | 1 | 1 | 12 | 25 | 30 | 40 |

- **A lower duct helps about as much as removing it.** Below 7 mm the heater block (4.5 mm) becomes the limit, so a
  low-profile duct keeps part cooling for the base and costs nothing in reach.
- **A longer nozzle lifts everything else.** It halves the margin on short rises: a 5 mm bank needs 2 to 8 mm instead
  of 20 to 30. Tall valley walls are still caught by the carriage and duct further out.
- **The nozzle cone is unchanged by either.** On real tiles that is what fails most cells, so neither change does much
  on hills: Smokies 1.0× water stays at 81 to 85% with grazes allowed. A longer nozzle can even lose a little,
  because of the duct modelled with it.
- **What would really help on hills:**
  - less exaggeration;
  - the export chamfering the land along overlay edges, so the cone has room;
  - a nozzle with a slimmer, steeper tip (a smaller flat, a narrower cone).

  The cone dimensions are among the measurements below.
- **Availability of a longer MK8 nozzle:** I found no MK8 nozzle sold 3 mm longer for an MK8 block. The thread is
  M6 × 1.0, and Volcano-length M6 nozzles exist for Volcano blocks. In a 10 mm MK8 block such a nozzle would protrude
  about 8 mm, with an unheated tip, and the nozzle must still seat against the heat break inside the block. Treat it
  as an experiment.

## Physics

- **Adhesion onto a finished surface.** With the shared layer grid, an overlay layer sits on the base the way any
  layer sits on the one below. The only differences are time and temperature. The bed stays at about 60 °C, so low
  parts stay warm, but the top of a 20 to 40 mm tile cools to about room temperature. PLA bonds to cold PLA when the
  squish is right, much as after a long layer time. Recommended settings for an overlay's first layer: +5 to 10 °C
  nozzle, slower (about 20 mm/s), fan off. Expect weaker bonding than in a continuous print; a thumbnail test will
  show it. PETG onto PLA bonds poorly, so keep one material.
- **First layer onto a non-flat surface.** Planar layers on the base's own grid handle it. The overlay's first layer
  in each column lands on the base's top terrace there, at the normal layer height. No first-layer squish is applied
  above the bed, and none is needed, because the base's top layer is the reference.
- **Z after a swap.** In one job Z isn't touched, and loading filament doesn't move the nozzle. A nozzle swap is not
  allowed between phases. If the job is restarted, or the motors go off, the reference is gone and the overlay will
  be off by whatever the re-homing error is (0.05 to 0.2 mm on a mechanical switch). That is enough to spoil adhesion
  or to drag.
- **Bed in place.** Nothing moves the part. The Ender 5's bed moves only in Z. The A350's bed moves in Y, as it did
  during the base print. The adhesion to the bed has to survive the longer job.
- **Nozzle drag and ooze.** A travel at layer height is normal when only lower layers exist. On a finished tile it
  can run into a hill, so `lift_travels()` lifts every travel whose path comes within 0.05 mm of the part to 1 mm
  above everything under the path. The checker treats contact at exactly the layer height (a neighbouring terrace at
  the same Z) as normal, as in any print. Orca has already retracted before each travel. A wipe retraces the line it
  just printed, which was checked.
- **Pockets.** terrainprint's `insert` water and `inlay` roads sit in pockets with vertical walls. Filled in place,
  the nozzle's flat tip (about 1 mm across, so 0.3 mm beyond the outer wall's line) runs inside the pocket wall for
  the pocket's full depth. The checker reports this as `nozzle_cone`. Overprinting needs overlays raised onto the
  surface (a 0.4 to 0.8 mm film for water, as `raised` roads already are). The alternative is pocket walls chamfered
  at least as flat as the nozzle cone. Either way the clearance is 0 instead of 0.15 mm.
- **Order of colours.** Each phase is checked against everything printed before it. Print the lowest and flattest
  colours first (water, roads) and the tall ones last (buildings), so the duct never has a building beside it.

## Alternatives

Swap counts are for a mountain tile 200 mm wide with about 50 mm of relief (the real default tile has 30 mm at 1.5×, so about 150 layers and proportionally fewer swaps), 0.2 mm layers, so about 250 layers.

| approach | manual swaps per tile | collision risk | finish | work by hand |
|---|---|---|---|---|
| **Orca single-extruder multi-material** (`M600` at every tool change, interleaved per layer) | Every layer holding k colours costs k−1 or k swaps. Roads climb with the land, so land + road share about 200 layers; water and buildings add more. **About 250 to 450 swaps.** The small test tile already needed 6 for a 1.2 mm lake. | none | best (one print, true bonding) | standing at the printer for a day; a wipe tower (off here) or a purge per swap. Not practical without an AMS/MMU; neither printer has one |
| **Colour by height only** (swap at set Z) | one per band | none | bands, not features | Shows water only where it is the lowest thing on the tile (coast, a reservoir at the base). Roads and buildings span every height. Fine for snow caps or a sea; not for this |
| **Print separately and glue** (terrainprint today: `insert` water, `inlay` roads, snap-in buildings) | 0 (one plate per colour) | none | good; visible seams, 0.1 to 0.15 mm gaps | many small pieces (streams, road fragments) to place and glue; small pieces are lost or don't fit |
| **Overprint** (this proposal) | **one per colour (3)** | the toolhead hits the part unless the land near the overlay is flat (table above) | very good where it works: no gaps, no glue | the swaps; removing the duct (if chosen) |

## Recommendation

Use **overprinting with the checker deciding piece by piece, and glue for the rest.**

1. terrainprint emits the overprint variant (done: water and roads a film on the surface, one 3MF of the parts of one
   object, one extruder each).
2. uckslice slices that 3MF once, runs `make_phased_program()` with the printer's toolhead, and checks each colour
   (done: the Overprint tab, the API and MCP tools). Pieces that collide are left out with `allow_partial`. Still to
   do: give them back to terrainprint as a "print separately" plate, with the tile keeping a pocket for each.
3. For mountain tiles nearly everything will fail on the Ender 5 as it is. Colour costs one glued insert plate per
   colour, as now. Removing the part-cooling duct for the overlay run would open up slopes to about 20°, but PLA
   overhangs then print without cooling. The overlays are flat films, so that matters little.

Single-extruder multi-material with manual swaps isn't worth it at hundreds of swaps per tile. Colour by height
doesn't show the features.

## The collision checker

`api/uckslice/overprint.py`:

- **`Toolhead` and `Solid`.** A stack of solids relative to the nozzle tip: cones (solids of revolution) for the
  nozzle and hex, boxes for the heater block, duct and carriage, and a beam spanning X for the gantry. The toolhead
  counts as solid from each part's underside upwards, so only the underside matters.
  - `TOOLHEADS["ender5"]` and `TOOLHEADS["a350"]` are the defaults.
  - Override with `.with_solid("duct", z=3.2, measured=True)` or `.without("duct")`.
- **`HeightMap`.** The part's highest material per column. Because the toolhead is closed upwards, the column maximum
  is exact for collisions with any mesh, not only 2.5D ones. Overhangs count as solid below, which is right: the
  nozzle can't go under them either.
  - `HeightMap.from_triangles(tris, res, "top")` rasterises a mesh (STL, OBJ, 3MF via `load_mesh`). `"bottom"` gives
    an overlay's underside.
  - `heightmap_from_moves()` builds the height map from printed G-code.
- **`envelope(base, toolhead)`.** The lowest safe nozzle-tip height everywhere: `max over offsets (H(x+dx, y+dy) −
  underside(dx, dy))`, a grey-scale dilation of the height map by the toolhead's underside.
  - Boxes are separable running maxima (van Herk/Gil-Werman, O(cells)).
  - Cones are discs in one-cell radius steps, each a union of row runs and each taken at its lowest point.
  - The result is conservative by at most about two cells against an exact placement, and never optimistic.
  - It keeps one map per solid, so a report can say what hits.
- **`check_gcode`, `check_moves`, `check_overlay_mesh`.**
  - From G-code (the faithful check): every extrusion is sampled every half cell, and travels are reported separately,
    since a travel can be lifted and an extrusion can't.
  - From a mesh, before slicing: each column's first layer, with the outline inset by half a line width.
  - Reports give `ok`, the minimum clearance, and connected collision regions (X/Y box, Z range, worst depth, the
    culprit solid, G-code lines).
- **`make_phased_program`, `split_tools`, `lift_travels`.** The G-code generation described above.
- **`presence` and `per_layer_swaps`.** Swap counts for the interleaved alternative.

Speed (this sandbox, gVisor): a 60 × 60 mm tile at 0.25 mm cells takes about 15 s, including parsing 33,000 lines.
A 150 mm export takes 3 to 5 minutes for three toolheads at 0.25 mm. The API's mesh check therefore runs on a 0.4 mm
grid (coarser above 800 cells a side), a few seconds per colour; the G-code check in the slice job stays at 0.25 mm.
Moving the dilation to C (scipy's `maximum_filter`) would make both fast.

## Orca experiments (OrcaSlicer 2.3.2-dev, production image)

| attempt | result |
|---|---|
| overlay STL alone, positioned at its true Z, `--arrange 0 --orient 0` | **dropped to the bed**: the G-code starts at Z 0.2 and `max_z_height` 1.2 instead of 4.6. `--ensure-on-bed` only lifts objects that are below the bed, and there is no option to keep a floating object up |
| base and overlay as two objects in one 3MF | the overlay is dropped to the bed, then **"gcode path conflicts found between lake and base"** and the slice is refused |
| **one object, two parts, a filament per part** (`model_settings.config`), two `--load-filaments` | **works**: true positions, one layer grid, interleaved per layer |
| same, with the composed filament profiles as they are | first fails with `filament_is_support's count 1 not equal to filament_colour's size 2`. Fixed by adding `"filament_is_support": ["0"]` to each filament file (compose.py should emit it) |
| Orca's interleaved output on a one-extruder Klipper printer | contains `M104 S210 T1` (preheat of the next filament), which Klipper rejects. `make_phased_program` strips it |
| default `retract_length_toolchange` | 10 mm at every tool change (more than the NG's 1.5 mm limit, see `printers/ender5/machine.json`). Set it to the normal retraction |
| a multi-filament slice's header | selects the first filament with `T0` (single-colour slices don't), which Klipper rejects. `make_phased_program` drops it |
| terrainprint's export as it is, `--arrange 0` | refused: "no object is fully inside the print volume". Arranged, it slices with all four parts at their true Z. uckslice re-centres the parts itself |

Post-processing a flat-bottomed overlay sliced on its own (`shift_z`) works only for pocket floors. Every overlay
that follows the land (raised roads, water films) needs the one-object slice.

## Toolhead dimensions

All defaults are **estimates** (`measured=False`). No dimensioned drawing of either toolhead turned up. These public
facts are the basis:

- **Micro Swiss NG:**
  - It uses MK8-type nozzles and an MK8-style heater block. Micro Swiss sells the NG's spare nozzles as "MK8" and
    "CM2 MK8" ([Micro Swiss, Universal NG](https://store.micro-swiss.com/products/micro-swiss-ng-direct-drive-extruder-1)).
    The replacement hotend assembly for the NG is an MK8 nozzle, MK8 heater block and titanium thermal break
    ([3DJake, Micro-Swiss hotend assembly](https://www.3djake.com/micro-swiss/hotend-assembly-2)).
  - One retail listing of a Micro Swiss MK8 heater block gives 20 × 20 × 10 mm
    ([Newegg listing](https://www.newegg.com/p/298-00MA-00097)). This is a weak source.
  - Micro Swiss lists a **STEP file** among the downloads for the NG
    ([Micro Swiss, NG for CR-10/Ender 3](https://store.micro-swiss.com/products/micro-swiss-ng-direct-drive-extruder)).
    Measuring that model would replace most of the guesses below. The duct and fan on this printer may still differ
    from it.
  - MK8 nozzle geometry (7 mm hex, about 13 mm long, a short cone to a flat of about 1 mm) is the common MK8 spec, not
    a Micro Swiss figure.
- **Snapmaker A350 single-extrusion module:** 90 × 51 × 91.5 mm (W × D × H), 0.4 mm nozzle, 275 °C
  ([Snapmaker support: single vs dual extrusion module](https://support.snapmaker.com/hc/en-us/articles/9162598063255-What-are-the-differences-between-Snapmaker-2-0-Dual-Extrusion-3D-Printing-Module-and-Single-Extrusion-3D-Printing-Module)).
  How far the nozzle protrudes below the module isn't published.

| solid | Ender 5 / Micro Swiss NG default | A350 default | basis |
|---|---|---|---|
| nozzle cone | flat r 0.5 at Z 0, r 3.5 at Z 2.0 | r 0.5 → 3.0 over 1.5 | MK8 shape, guess |
| nozzle hex | r 4.05, Z 2.0 to 4.5 | r 4.05, Z 1.5 to 4.0 | 7 mm A/F hex; protrusion guess |
| heater block (+ sock) | box ±11 mm, underside Z 4.5 | box ±9 mm, Z 4.0 | 20 × 20 block + 1 mm sock; **nozzle assumed centred** |
| part-cooling duct | box ±25 mm, underside Z 4.0 | module underside ±45 × ±25.5 mm at Z 6.0 | **guess**; A350 footprint = published module size |
| carriage / body | box X ±35, Y −30..40, Z 15 | (in the module) | guess |
| gantry | X beam, Y 5..30 behind the nozzle, Z 45 | X linear module, Y 25.5..110, Z 30 | guess |

### Measurements to take (calipers, printer cold, nozzle at Z 0 on a sheet of paper)

For each printer, measure from the nozzle tip and the nozzle axis. +X is right and +Y is back, as the G-code sees
them.

1. **Nozzle protrusion:** the height of the heater block's (or sock's) underside above the tip.
2. **Nozzle:** the diameter of the flat at the tip, the hex size, and where the hex starts and ends above the tip.
3. **Heater block with sock:** its X/Y extents from the nozzle axis. The MK8 block is offset: the heater cartridge
   side is longer.
4. **Part-cooling duct:** the height of its lowest point above the tip, and its X/Y extents. Also note whether it
   comes off easily for an overlay run.
5. **Carriage, extruder, fans:** the height of the lowest point of anything else within 40 mm of the nozzle, and its
   extents.
6. **Gantry:** the height of the underside of the X beam (Ender 5) or X linear module (A350) above the tip, and its
   Y range relative to the nozzle.
7. **A350 only:** whether the nozzle sits centred in the 90 × 51 mm module, and how far it protrudes below the module.

Enter them with `TOOLHEADS["ender5"].with_solid(name, …, measured=True)`, or edit the defaults in `overprint.py`.

## Next steps

1. Take the toolhead measurements. Download the NG STEP file and check the values against it.
2. uckprint: deploy the Ender 5's swap macros (pending the owner's OK); decide on `idle_timeout` during a swap.
3. A first real test on a small flat tile: a 40 mm square with a raised lake. Check the bond, the drag at the shore,
   the 0.5 mm graze allowance, and Z after the swap.
4. Give the pieces `allow_partial` leaves out back to terrainprint as a "print separately" plate.
5. terrainprint: terrace buildings on slopes; keep films about 1 mm clear of buildings (see the buildings section).
6. Faster checks (a C dilation), so the web check can run on the 0.25 mm grid.

Running it: tests with `pytest tests/test_overprint.py tests/test_overprint_api.py` in the API image. The research
scripts `docs/overprint/build.mts` and `analyse.py` rebuild the real tiles and maps; run `build.mts` against
terrainprint 926ae20 or later.
