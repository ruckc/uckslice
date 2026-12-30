# CNC jobs

uckslice takes **finished CNC toolpaths** (G-code made elsewhere: terrainprint, CAM programs) for printers with a CNC
toolhead, today the Snapmaker 2.0 A350. Nothing is generated or sliced: the file is the toolpath. uckslice checks it,
keeps it as a job (a G-code version of the catalog item), and sends it to uckprint **held**. It starts only when a
person releases it at the machine, after fitting and declaring the bit and zeroing the work origin.
Code: `api/uckslice/cnc.py` (checks and summary), `api/uckslice/cnc_api.py` (API), `api/uckslice/mcp/cnc_tools.py`
(MCP); web: the file's page, `/models/<id>` (the CNC tab). Schema: migration `0013_cnc_jobs.sql` (`jobs.cnc`).
Issues #36-#41.

## Files

Catalog items of kind `cnc`: `.cnc` and `.nc` files, uploaded like any model (web, `POST /api/models`, MCP
`upload_model`). They can't be sliced or lasered.

## Coordinates

Relative to the **work origin** zeroed on the machine. **Z0 is the top of the stock**; the origin is its centre
(`stock-top-center`) or its front-left corner (`stock-top-front-left`). Only the toolpath's X/Y size can be checked
against the CNC work area (`cnc.area` in `printers.yaml`, A350: 320 x 350 mm).

## Checks

A file is refused (422 with the list of errors) when it has:

- E words or heater commands (M104/M109/M140/M190): FDM G-code;
- G28 (homing clears the work origin) or G53 (machine coordinates);
- an X/Y move before the first lift to a safe Z (stock top + 1 mm): uckprint lifts to the file's highest Z on pause
  and cancel, so the file starts with e.g. `G0 Z5`;
- `M3`/`M4` without `P<percent 0-100>`: the Snapmaker 50 W CNC module ignores S;
- a move below Z0 with the spindle off, or before a `G4` dwell after the spindle starts (M3 doesn't wait for it);
- an X/Y rapid below the safe Z, or a rapid down below it;
- a move below the stock's bottom (`-stock z`): declare thicker stock for a through-cut allowance;
- feed moves with the spindle on outside the declared stock footprint (declare stock including any margin for
  cutting around a part);
- an X/Y extent larger than the CNC work area, or a cut deeper than its limit (`cnc.max_depth_mm`, A350: 20 mm).

uckprint (v0.6.0) checks G28, G53, the spindle, the dwell and the depth again on upload.

## The job

`POST /api/cnc/jobs` (MCP `create_cnc_job`, scope `uckslice.slice`):

```json
{"model_id": 12, "printer": "a350", "bit": {"type": "flat", "diameter_mm": 3.175, "flutes": 2},
 "spindle_rpm": 12000, "stock_mm": {"x": 100, "y": 80, "z": 20}, "origin": "stock-top-center",
 "material": "MDF", "estimated_time_s": 1800,
 "sequence": {"group": "tile-42", "index": 0, "count": 2, "label": "roughing"}}
```

`bit.type` is `flat`, `ball` or `v` (`angle_deg` for v bits). `sequence` (optional, `index` 0-based) is for parts made
of several files (roughing, finishing, underside). Returns the job and its `analysis`. `POST /api/cnc/preview` (MCP
`check_cnc_file`, scope `uckslice.read`) checks without saving and adds toolpath `segments`
`[x0, y0, z0, x1, y1, z1, cut]`.

Sending (`POST /api/jobs/{id}/send`, MCP `send_job_to_printer`) makes a held uckprint job with
`requirements = {tool: "cnc", bit, sequence}` and `metadata = {estimated_time_s, cnc: {spindle_rpm, stock_mm, origin,
material}}`, named `<file> 2/3 finishing` for sequences. uckslice's Print button never starts a CNC job.

## At the machine (uckprint)

- Readiness: a person declares `{state: ready, tool: cnc, bit: {type, diameter_mm}}`; a job made for another bit is
  blocked (`tool_mismatch`).
- Sequences: part k waits until part k-1 of its group completed (`sequence_order`); other jobs wait while a group is
  part-way (`sequence_in_progress`). Re-zero Z after each bit change (`set_work_origin` with axes `[z]`); never home
  between parts.
- Pause and cancel lift to the job's highest Z and stop the spindle; resume restarts it, dwells and feeds back down.
  The enclosure door must be closed.

Nothing has run on the real A350 yet: run the first jobs in scrap, with a hand near the stop button.
