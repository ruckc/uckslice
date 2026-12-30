# Overprinting: a second colour printed onto a finished part

Status: **research and prototype**. Nothing here is wired into the API or UI, and none of it has been printed yet.
The code is in `api/uckslice/overprint.py` and the tests in `api/tests/test_overprint.py`.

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

**On real tiles (next section) the default tile mostly fails, and a flat coastal town passes.** The default tile is
the Great Smoky Mountains at 1:45,000, 30 mm of relief at 1.5×. With the duct on, about 1% of its water area and 3%
of its roads pass; at 1.0× with the duct off, 28% of water and 31% of roads pass, or about 80% if the export
chamfers the edges the nozzle only grazes. Beaufort, NC (flat, coastal) passes everywhere on both printers, with
those chamfers. Gatlinburg (a town in a narrow mountain valley, 1:15,000) fails almost completely.

**So the checker should decide piece by piece:** overprint the pieces that pass, glue the rest.

## Real tiles

Tiles built with terrainprint's own pipeline: its `Builder` run under Node from the unmodified source, USGS 3DEP
elevation, OpenStreetMap features, 200 mm wide, 0.5 mm surface spacing, water and streams in insert mode, streets
in inlay mode, buildings separate. They were then turned into the overprint variant this needs, which terrainprint
doesn't export yet:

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
| beaufort-1.0 | Ender 5 NG, duct on | 100% (100%) | 85% (100%) | 1/1, area 72% (100%) | -0.5 |
| beaufort-1.0 | Ender 5 NG, duct off | 100% (100%) | 85% (100%) | 1/1, area 72% (100%) | -0.5 |
| beaufort-1.0 | A350 module | 100% (100%) | 85% (100%) | 1/1, area 71% (100%) | -0.5 |
| beaufort-1.5 | Ender 5 NG, duct on | 99% (100%) | 85% (100%) | 1/1, area 72% (100%) | -0.7 |
| beaufort-1.5 | Ender 5 NG, duct off | 99% (100%) | 85% (100%) | 1/1, area 72% (100%) | -0.7 |
| beaufort-1.5 | A350 module | 99% (100%) | 85% (100%) | 1/1, area 70% (100%) | -0.7 |
| gatlinburg-1.0 | Ender 5 NG, duct on | 0% (3%) | 4% (17%) | 0/9, area 0% (0%) | -13.4 |
| gatlinburg-1.0 | Ender 5 NG, duct off | 10% (22%) | 11% (47%) | 0/9, area 7% (30%) | -8.2 |
| gatlinburg-1.0 | A350 module | 0% (3%) | 3% (17%) | 0/9, area 0% (0%) | -12.0 |
| gatlinburg-1.5 | Ender 5 NG, duct on | 0% (0%) | 1% (7%) | 0/9, area 0% (0%) | -22.2 |
| gatlinburg-1.5 | Ender 5 NG, duct off | 0% (3%) | 5% (15%) | 0/9, area 0% (2%) | -13.4 |
| gatlinburg-1.5 | A350 module | 0% (0%) | 1% (5%) | 0/9, area 0% (0%) | -21.2 |
| smokies-1.0 | Ender 5 NG, duct on | 18% (52%) | 17% (51%) | – | -9.8 |
| smokies-1.0 | Ender 5 NG, duct off | 28% (79%) | 31% (86%) | – | -4.5 |
| smokies-1.0 | A350 module | 20% (59%) | 17% (54%) | – | -8.5 |
| smokies-1.5 | Ender 5 NG, duct on | 1% (4%) | 3% (14%) | – | -16.8 |
| smokies-1.5 | Ender 5 NG, duct off | 14% (46%) | 14% (45%) | – | -9.1 |
| smokies-1.5 | A350 module | 1% (8%) | 5% (17%) | – | -15.8 |

The maps are in `docs/overprint/<tile>-<toolhead>.png`:

- **Colours:** green = can overprint, yellow-green = the nozzle grazes an edge by up to 0.5 mm, other colours = must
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
- **The A350 module does about as well as the Ender 5 with its duct on,** that is, poorly on hills. Its estimated
  underside is low and wide.
- **Exaggeration matters most.** Going from 1.0× to 1.5× roughly halves what passes on the Smokies tile.
- **Gatlinburg fails at either exaggeration.** At 1:15,000 a valley town gets the same vertical scale per millimetre
  of map as a much steeper landscape.
- **Every piece that fails anywhere has to be glued whole, or split.** So whole-piece pass rates are lower than the
  area shares.

## How it would work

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
   - At a swap it lifts above the whole part, parks, and sends the printer's swap G-code.
   - It builds a height map of everything printed so far from the G-code itself, and checks every extrusion of the new
     phase against it.
   - It lifts every travel move that would cross the part.
   - It undoes the tool-change retraction where two chunks of one colour now follow each other.
   - It drops Orca's `M104 … T1`. Klipper rejects `T1` on a printer with one extruder, which also breaks Orca's own
     interleaved output on the Ender 5.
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

### Printer side (not done: these touch uckprint's `printer.cfg`, not this repo)

The Ender 5's Klipper config has `[pause_resume]` but no `M600`. uckprint runs Klipper jobs through
`virtual_sdcard`, so a `PAUSE` inside the file pauses the job natively, and uckprint shows the printer as paused and
offers resume. A macro along these lines is needed:

```
[gcode_macro M600]
description: Filament swap for overprinting: park, pause, keep everything on
gcode:
  SET_IDLE_TIMEOUT TIMEOUT=7200   ; keep the steppers (and the bed's Z) on during a long swap
  SAVE_GCODE_STATE NAME=m600
  PAUSE                           ; uckprint shows the job paused; resume there after loading and purging
```

The A350 runs Snapmaker's Marlin. Whether it honours `M600` hasn't been checked. If it ignores it, the swap is a pause
from the touchscreen or from uckprint at that line. This must be checked before the first try.

## A longer nozzle or a lower duct

Same tiles and checks, Ender 5 NG variants. "Nozzle +3 mm" raises everything above the nozzle cone by 3 mm, duct
included: block underside 7.5 mm, duct 7 mm. "Low duct" keeps the nozzle and puts the duct's lowest point at 7 mm,
20 mm out. Both are hypothetical.

| tile | toolhead | water | roads | min clearance |
|---|---|---|---|---|
| beaufort-1.0 | Ender 5 NG, duct off | 100% (100%) | 85% (100%) | -0.5 |
| beaufort-1.0 | Ender 5 NG, nozzle +3 mm | 100% (100%) | 85% (100%) | -0.5 |
| beaufort-1.0 | Ender 5 NG, low duct (7 mm) | 100% (100%) | 85% (100%) | -0.5 |
| beaufort-1.5 | Ender 5 NG, duct off | 99% (100%) | 85% (100%) | -0.7 |
| beaufort-1.5 | Ender 5 NG, nozzle +3 mm | 99% (100%) | 85% (100%) | -0.7 |
| beaufort-1.5 | Ender 5 NG, low duct (7 mm) | 99% (100%) | 85% (100%) | -0.7 |
| gatlinburg-1.0 | Ender 5 NG, duct off | 10% (22%) | 11% (47%) | -8.2 |
| gatlinburg-1.0 | Ender 5 NG, nozzle +3 mm | 1% (5%) | 7% (36%) | -10.4 |
| gatlinburg-1.0 | Ender 5 NG, low duct (7 mm) | 3% (8%) | 8% (38%) | -8.5 |
| gatlinburg-1.5 | Ender 5 NG, duct off | 0% (3%) | 5% (15%) | -13.4 |
| gatlinburg-1.5 | Ender 5 NG, nozzle +3 mm | 0% (2%) | 3% (11%) | -19.2 |
| gatlinburg-1.5 | Ender 5 NG, low duct (7 mm) | 0% (2%) | 4% (12%) | -16.3 |
| smokies-1.0 | Ender 5 NG, duct off | 28% (79%) | 31% (86%) | -4.5 |
| smokies-1.0 | Ender 5 NG, nozzle +3 mm | 25% (76%) | 25% (75%) | -6.8 |
| smokies-1.0 | Ender 5 NG, low duct (7 mm) | 26% (77%) | 27% (79%) | -5.6 |
| smokies-1.5 | Ender 5 NG, duct off | 14% (46%) | 14% (45%) | -9.1 |
| smokies-1.5 | Ender 5 NG, nozzle +3 mm | 13% (47%) | 12% (39%) | -13.8 |
| smokies-1.5 | Ender 5 NG, low duct (7 mm) | 11% (39%) | 13% (41%) | -11.9 |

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
  on hills: Smokies 1.0× water stays at about 25 to 28%. A longer nozzle can even lose a little, because of the duct
  modelled with it.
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

1. terrainprint emits an overprint variant: water and roads raised onto the surface (no pockets, clearance 0), and the
   placed parts in one 3MF as parts of one object, one filament each. This is the input to step 2.
2. uckslice slices that 3MF once, runs `make_phased_program()` with the printer's toolhead, and checks each colour.
   Every overlay piece that passes stays in the phased program. Every piece that fails is moved into its own "print
   separately" plate, with the tile keeping a pocket for it (today's insert/snap geometry).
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

Speed: a 60 × 60 mm tile at 0.25 mm cells takes about 15 s, including parsing 33,000 lines, in this sandbox (gVisor).
For a 200 mm tile, use 0.5 mm cells (the error is under one cell of slope), or move the dilation to C (scipy's
`maximum_filter`) if the checker goes into the API.

## Orca experiments (OrcaSlicer 2.3.2-dev, production image)

| attempt | result |
|---|---|
| overlay STL alone, positioned at its true Z, `--arrange 0 --orient 0` | **dropped to the bed**: the G-code starts at Z 0.2 and `max_z_height` 1.2 instead of 4.6. `--ensure-on-bed` only lifts objects that are below the bed, and there is no option to keep a floating object up |
| base and overlay as two objects in one 3MF | the overlay is dropped to the bed, then **"gcode path conflicts found between lake and base"** and the slice is refused |
| **one object, two parts, a filament per part** (`model_settings.config`), two `--load-filaments` | **works**: true positions, one layer grid, interleaved per layer |
| same, with the composed filament profiles as they are | first fails with `filament_is_support's count 1 not equal to filament_colour's size 2`. Fixed by adding `"filament_is_support": ["0"]` to each filament file (compose.py should emit it) |
| Orca's interleaved output on a one-extruder Klipper printer | contains `M104 S210 T1` (preheat of the next filament), which Klipper rejects. `make_phased_program` strips it |
| default `retract_length_toolchange` | 10 mm at every tool change (more than the NG's 1.5 mm limit, see `printers/ender5/machine.json`). Set it to the normal retraction |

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

1. Take the measurements. Download the NG STEP file and check the values against it.
2. In terrainprint (a separate repo): an "overprint" output with raised water and roads, clearance 0, and one 3MF of
   the placed parts as parts of one object.
3. Real tiles are done (above). Next: split the failing pieces into glue plates automatically, and make the export
   chamfer the edges the nozzle only grazes.
4. In uckprint's Ender 5 `printer.cfg`: an `M600` macro (above), and a decision on `idle_timeout`. Find out how the
   A350 firmware treats `M600`.
5. Profiles: add `filament_is_support` to the composed filaments, and an overprint machine overlay with
   `change_filament_gcode`, `retract_length_toolchange` and `interface_shells`.
6. A first real test on a small flat tile: a 40 mm square with a raised lake. Check the bond, the drag at the shore,
   and Z after the swap.
7. Only then, an API route: upload a multi-part 3MF, get a phased program and a report.

Running the prototype: tests with `pytest tests/test_overprint.py` in the API image. To try a real slice, compose the
profiles, add the three machine/process keys above, slice a `write_3mf` file with two `--load-filaments`, and pass the
G-code to `make_phased_program(text, TOOLHEADS["ender5"], "ender5")`.
