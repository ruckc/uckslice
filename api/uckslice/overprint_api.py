"""Overprinting (docs/overprint.md): one colour after another onto the part still on the bed.

The model is a multi-part 3MF (terrainprint's overprint export): ONE object whose parts are named land, water, roads,
buildings at their true positions, with an extruder number per part in print order (Metadata/model_settings.config).
The person picks a filament per part, in print order, base first. Each colour is a phase: all of it is printed, the
printer parks above the part and pauses for the filament swap ("; OVERPRINT_SWAP <part> <filament>", then
FILAMENT_SWAP COLOR=<part>-<filament>: uckprint pauses there), and
the next colour is printed onto what is there.

* POST /api/overprint/check: before slicing, from the meshes. For every overlay phase, can the toolhead (overprint.py:
  the Ender 5's Micro Swiss NG with or without its duct, the A350's 3D printing module) reach every point of every
  piece of the part without touching what the phases before it left on the bed? Per phase: ok, the least clearance,
  the colliding regions (part, piece, X/Y box, which toolhead solid). A top-down pass/fail picture (PNG).
* POST /api/overprint/jobs: the same check, then a slice job (queued like any other): one Orca slice of all parts with
  one filament per extruder slot, turned into colour phases by overprint.make_phased_program, which checks every
  overlay phase again from the G-code and lifts travels over the part. Refused when a phase fails, unless
  allow_partial: then the failing pieces (one lake, one building) are left out; print them separately and glue them.
"""
import base64
import functools
import io
import json
import logging
import math
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import catalog
from . import overprint as op
from .auth import identity

log = logging.getLogger("uckslice.overprint")
router = APIRouter(tags=["overprint"])

RES = 0.4  # mesh check grid (mm), for a quick answer (the G-code check after slicing uses 0.25); coarser for large
# models, so a side has at most MAX_CELLS cells
MAX_CELLS = 800
FIRST_LAYER = 0.2  # the base profiles' first layer and layer height
# The nozzle (cone or hex, not the heater block, duct or carriage) touching printed plastic by up to graze_mm is a
# graze, not a collision: at the overlay's first layer the hot tip smears a fraction of a millimetre off a bank or a
# neighbouring film edge. terrainprint's real exports graze along most film edges, even on flat towns; refusing those
# would refuse nearly everything. graze_mm=0 is the strict check.
NOZZLE = ("nozzle_cone", "nozzle_hex")
GRAZE_MM = 0.5
MAX_REGIONS = 50  # per phase, in a response
MAP_PX = 720  # the longer side of the pass/fail picture
# only the overprint slice: perimeters where two parts (colours) meet, so each part is closed on its own
SLICE_OVERRIDES = {"interface_shells": "1"}

COLOURS = {"base": (150, 150, 150), "pass": (40, 170, 60), "edge": (0, 200, 220), "duct": (220, 30, 30),
           "heater_block": (255, 140, 0), "carriage": (150, 60, 200), "nozzle_cone": (230, 0, 160),
           "nozzle_hex": (255, 90, 180), "gantry": (120, 0, 0)}
LEGEND = [("base", "the base (first colour)"), ("pass", "the toolhead clears it"),
          ("edge", "the nozzle grazes an edge (allowed)"), ("nozzle_cone", "nozzle cone hits"),
          ("nozzle_hex", "nozzle hex hits"), ("heater_block", "heater block hits"), ("duct", "cooling duct hits"),
          ("carriage", "carriage hits"), ("gantry", "gantry hits")]


class Colour(BaseModel):
    part: str = Field(min_length=1, max_length=80)
    filament: str = Field(min_length=1, max_length=40)


class ToolheadOptions(BaseModel):
    duct: bool = True  # Ender 5: the part-cooling duct stays on (it is the lowest solid beside the nozzle)


class OverprintBody(BaseModel):
    model_id: int
    printer: str
    nozzle: str
    colours: list[Colour] = Field(min_length=2, max_length=8)  # print order, base first
    toolhead: ToolheadOptions = ToolheadOptions()
    allow_partial: bool = False  # leave out the overlay pieces that fail instead of refusing
    graze_mm: float = Field(GRAZE_MM, ge=0, le=1)  # the nozzle may graze printed plastic by this much (0 = strict)


def toolhead_for(printer: str, opts: "ToolheadOptions | dict") -> op.Toolhead:
    th = op.TOOLHEADS.get(printer)
    if th is None:
        raise HTTPException(422, f"no toolhead dimensions for printer {printer!r} (known: {', '.join(op.TOOLHEADS)})")
    duct = opts.duct if isinstance(opts, ToolheadOptions) else bool(opts.get("duct", True))
    if not duct and printer == "ender5":
        th = th.without("duct")
    return th


@functools.lru_cache(maxsize=2)  # parsed parts of the models last checked (a 150 mm tile: ~45 MB)
def _parts_cached(path: str, sha: str) -> tuple[op.Part, ...]:
    return tuple(op.read_parts(Path(path).read_bytes()))


def model_parts(st, model_id: int) -> tuple[dict, list[op.Part]]:
    """The catalog model and its named parts (3MF only)."""
    try:
        m = catalog.get_model(st.db, model_id)
    except catalog.CatalogError as e:
        raise HTTPException(422 if e.status == 404 else e.status, e.message)
    if not m["filename"].lower().endswith(".3mf"):
        raise HTTPException(422, f"model {model_id} is not a 3MF: overprinting needs one object made of named parts")
    f = catalog.model_file(st.s.data_dir, m)
    if not f.is_file():
        raise HTTPException(409, f"the file of model {model_id} is missing")
    try:
        parts = list(_parts_cached(str(f), m.get("sha256") or ""))
    except Exception as e:  # a broken archive or XML: the person's file
        raise HTTPException(422, f"cannot read the parts of this 3MF: {e}")
    return m, parts


def parts_view(parts: list[op.Part]) -> list[dict]:
    out = []
    for p in parts:
        v = p.tris.reshape(-1, 3)
        lo, hi = v.min(0), v.max(0)
        out.append({"name": p.name, "extruder": p.extruder, "colour": p.colour, "triangles": len(p.tris),
                    "pieces": len(op.pieces(p.tris)),
                    "bounds_mm": {"min": [round(float(x), 2) for x in lo], "max": [round(float(x), 2) for x in hi]}})
    return out


@router.get("/api/overprint/models/{model_id}/parts")
def r_parts(model_id: int, request: Request):
    """The named parts of a multi-part 3MF, in the file's print order (extruder numbers): the colours it can be
    overprinted in. 422 for files that are not 3MF."""
    _, parts = model_parts(request.app.state, model_id)
    return {"model_id": model_id, "parts": parts_view(parts)}


def _bounds(tris: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    lo = np.min([t.reshape(-1, 3).min(0) for t in tris], axis=0)
    hi = np.max([t.reshape(-1, 3).max(0) for t in tris], axis=0)
    return lo, hi


def _validate(st, body: OverprintBody) -> tuple[dict, dict, list[op.Part], op.Toolhead]:
    p = st.printers.get(body.printer)
    if p is None:
        raise HTTPException(422, "unknown printer")
    if "fdm" not in (p.get("tools") or ["fdm"]):
        raise HTTPException(422, f"{p['name']} has no 3D printing toolhead")
    if p.get("nozzles") and body.nozzle not in p["nozzles"]:
        raise HTTPException(422, f"{p['name']} has no {body.nozzle} mm nozzle")
    known = set(st.profiles.listing().get("filaments") or [])
    unknown = sorted({c.filament for c in body.colours} - known)
    if unknown:
        raise HTTPException(422, f"unknown filament(s): {', '.join(unknown)}")
    th = toolhead_for(body.printer, body.toolhead)
    m, parts = model_parts(st, body.model_id)
    names = [q.name for q in parts]
    if len(parts) < 2:
        raise HTTPException(422, f"model {body.model_id} has {len(parts)} part(s): overprinting needs a base and at "
                                 "least one more part")
    asked = [c.part for c in body.colours]
    missing = [a for a in asked if a not in names]
    if missing:
        raise HTTPException(422, f"no part named {', '.join(missing)} (the parts are {', '.join(names)})")
    if len(set(asked)) != len(asked):
        raise HTTPException(422, "each part can have only one colour")
    by_name = {q.name: q.tris for q in parts}
    lo, hi = _bounds([by_name[a] for a in asked])
    size = hi - lo
    if size[0] > float(p["bed"]["x"]) or size[1] > float(p["bed"]["y"]):
        raise HTTPException(422, f"the model ({size[0]:.0f} x {size[1]:.0f} mm) is larger than the bed of {p['name']}")
    return p, m, parts, th


def _region(r: op.Region, part: str, piece: int) -> dict:
    return {"part": part, "piece": piece, "x_min": round(r.x_min, 2), "y_min": round(r.y_min, 2),
            "x_max": round(r.x_max, 2), "y_max": round(r.y_max, 2), "z_min": round(r.z_min, 2),
            "z_max": round(r.z_max, 2), "worst_mm": round(r.worst, 2), "solid": r.culprit, "samples": r.samples}


def check(st, body: OverprintBody, picture: bool = True) -> dict:
    """The mesh check of every phase (see the module doc). With allow_partial, failing overlay pieces are dropped and
    the later phases are checked against what is really printed. Returns the response, plus `_keep` (part -> the
    triangles that will be printed) for the job."""
    p, m, parts, th = _validate(st, body)
    by_name = {q.name: q.tris for q in parts}
    asked = [c.part for c in body.colours]
    lo, hi = _bounds([by_name[a] for a in asked])
    res = max(RES, float(max(hi[0] - lo[0], hi[1] - lo[1])) / MAX_CELLS)
    frame = op.HeightMap.grid(float(lo[0]) - 2, float(lo[1]) - 2, float(hi[0]) + 2, float(hi[1]) + 2, res)
    line_width = float(body.nozzle) * 1.125
    paint = np.zeros(frame.shape + (3,), np.uint8)
    painted = np.zeros(frame.shape, bool)
    phases, keep, dropped = [], {}, []
    base: op.HeightMap | None = None
    for k, c in enumerate(body.colours):
        tris = by_name[c.part]
        if k == 0:
            base = op.HeightMap.from_triangles(tris, res, "top", frame=frame)
            keep[c.part] = tris
            phases.append({"phase": 1, "part": c.part, "filament": c.filament, "ok": True, "min_clearance_mm": None,
                           "pieces": len(op.pieces(tris)), "failing_pieces": 0, "grazing_pieces": 0,
                           "dropped_pieces": 0, "regions": [],
                           "regions_total": 0})
            if picture:
                on = base.z > 1e-6  # from_triangles: 0 where there is no material
                if on.any():
                    z = base.z
                    shade = 110 + 110 * (z - z[on].min()) / max(1e-6, float(np.ptp(z[on])))
                    paint[on] = np.stack([shade[on]] * 3, -1).astype(np.uint8)
                    painted |= on
            continue
        env = op.envelope(base, th)
        kept, regions, failing, grazing, worst = [], [], 0, 0, math.inf
        for n, piece in enumerate(op.pieces(tris), 1):
            ob = op.HeightMap.from_triangles(piece, res, "bottom", margin=2 * res)
            x, y, zt = op.overlay_points(ob, FIRST_LAYER, line_width)
            if not len(x):
                kept.append(piece)
                continue
            rep = op.check_points(env, x, y, zt)
            worst = min(worst, rep.min_clearance)
            clr = zt - env.at(x, y)
            cul = np.array(env.culprit(x, y)) if (clr < 0).any() else np.full(len(x), "", object)
            bad = clr < 0
            hard = bad & ~(np.isin(cul, NOZZLE) & (clr >= -body.graze_mm))
            if bad.any() and not hard.any():
                grazing += 1
            if picture:
                rgb = np.tile(np.array(COLOURS["pass"], np.uint8), (len(x), 1))
                for name, col in COLOURS.items():
                    sel = bad & (cul == name)
                    if sel.any():
                        rgb[sel] = col
                rgb[bad & ~hard] = COLOURS["edge"]
                ii = np.clip(np.round((x - frame.x0) / res).astype(int), 0, frame.shape[1] - 1)
                jj = np.clip(np.round((y - frame.y0) / res).astype(int), 0, frame.shape[0] - 1)
                paint[jj, ii] = rgb
                painted[jj, ii] = True
            if not hard.any():
                kept.append(piece)
                continue
            failing += 1
            hr = op.check_points(env, x[hard], y[hard], zt[hard])  # the collisions, without the grazes
            regions += [_region(r, c.part, n) for r in hr.regions]
            if body.allow_partial:
                lo_p, hi_p = piece.reshape(-1, 3).min(0), piece.reshape(-1, 3).max(0)
                dropped.append({"part": c.part, "piece": n, "x_min": round(float(lo_p[0]), 2),
                                "y_min": round(float(lo_p[1]), 2), "x_max": round(float(hi_p[0]), 2),
                                "y_max": round(float(hi_p[1]), 2), "worst_mm": round(rep.min_clearance, 2)})
            else:
                kept.append(piece)
        regions.sort(key=lambda r: r["worst_mm"])
        total = len(kept) + (failing if body.allow_partial else 0)
        phases.append({"phase": k + 1, "part": c.part, "filament": c.filament, "ok": failing == 0,
                       "min_clearance_mm": round(worst, 2) if math.isfinite(worst) else None,
                       "pieces": total, "failing_pieces": failing, "grazing_pieces": grazing,
                       "dropped_pieces": failing if body.allow_partial else 0, "regions": regions[:MAX_REGIONS],
                       "regions_total": len(regions)})
        if kept:
            keep[c.part] = np.concatenate(kept)
            base = base.union(op.HeightMap.from_triangles(keep[c.part], res, "top", frame=frame))
    ok = all(ph["ok"] for ph in phases)
    out = {"ok": ok, "printable": ok or (body.allow_partial and len(keep) > 1), "toolhead": th.name,
           "phases": phases, "dropped": dropped, "skipped_parts": [q.name for q in parts if q.name not in asked],
           "bounds_mm": {"x": [round(float(lo[0]), 2), round(float(hi[0]), 2)],
                         "y": [round(float(lo[1]), 2), round(float(hi[1]), 2)]},
           "_keep": keep}
    if picture:
        out["map"] = _picture(paint, painted, frame)
    return out


def _picture(paint: np.ndarray, painted: np.ndarray, frame: op.HeightMap) -> dict:
    """Top-down PNG (+Y at the top), white where there is nothing, as a data URL; and its legend."""
    from PIL import Image
    rgb = np.where(painted[..., None], paint, np.uint8(255))
    img = Image.fromarray(np.ascontiguousarray(np.flipud(rgb)))
    scale = MAP_PX / max(img.size)
    img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    used = {tuple(int(v) for v in c) for c in np.unique(paint[painted].reshape(-1, 3), axis=0)} if painted.any() else set()
    legend = [{"key": k, "label": label, "colour": "#%02x%02x%02x" % COLOURS[k]} for k, label in LEGEND
              if COLOURS[k] in used or k in ("base", "pass")]
    ny, nx = frame.shape
    return {"png": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
            "x_mm": [round(frame.x0, 2), round(frame.x0 + (nx - 1) * frame.res, 2)],
            "y_mm": [round(frame.y0, 2), round(frame.y0 + (ny - 1) * frame.res, 2)], "legend": legend}


def public(res: dict) -> dict:
    return {k: v for k, v in res.items() if not k.startswith("_")}


@router.post("/api/overprint/check")
def r_check(body: OverprintBody, request: Request):
    """Check an overprint plan from the meshes (nothing is sliced or saved): per phase ok, min_clearance_mm, regions
    (part, piece, X/Y box, solid), and map (a top-down PNG data URL with its legend)."""
    return public(check(request.app.state, body))


def errors(res: dict) -> list[str]:
    out = []
    for ph in res["phases"]:
        if ph["ok"]:
            continue
        out.append(f"{ph['part']} ({ph['filament']}): {ph['failing_pieces']} of {ph['pieces']} piece(s) collide, "
                   f"worst {-(ph['min_clearance_mm'] or 0):.2f} mm")
        for r in ph["regions"][:10]:
            out.append(f"{r['part']} piece {r['piece']}: {r['solid']} hits by {-r['worst_mm']:.2f} mm at X "
                       f"{r['x_min']:.1f}..{r['x_max']:.1f}, Y {r['y_min']:.1f}..{r['y_max']:.1f}")
    return out


def create_job(st, body: OverprintBody, actor: str | None) -> tuple[int, dict]:
    """Check, then queue the overprint slice as a job. 422 with {errors, phases} when a phase fails (and allow_partial
    is off, or nothing would be left to overprint)."""
    res = check(st, body, picture=False)
    if not res["printable"]:
        raise HTTPException(422, {"message": "the toolhead would hit the part: print the failing pieces separately "
                                             "and glue them in place, or set allow_partial to leave them out",
                                  "errors": errors(res), "phases": res["phases"]})
    p = st.printers[body.printer]
    keep = res["_keep"]
    colours = [c for c in body.colours if c.part in keep]
    # the parts as one object, centred on the bed and standing on it (Orca keeps this position: placed)
    lo, hi = _bounds([keep[c.part] for c in colours])
    shift = np.array([float(p["bed"]["x"]) / 2 - (lo[0] + hi[0]) / 2, float(p["bed"]["y"]) / 2 - (lo[1] + hi[1]) / 2,
                      -lo[2]])
    m = catalog.get_model(st.db, body.model_id)
    name = catalog.safe_filename(Path(m["filename"]).stem + "-overprint.3mf")
    rec = {"colours": [c.model_dump() for c in colours],
           "toolhead": {"name": res["toolhead"], **body.toolhead.model_dump()},
           "allow_partial": body.allow_partial, "graze_mm": body.graze_mm, "dropped": res["dropped"],
           "skipped_parts": res["skipped_parts"],
           "check": [{k: v for k, v in ph.items() if k != "regions"} for ph in res["phases"]],
           "offset_mm": [round(float(v), 3) for v in shift], "phases": None}
    jid = st.db.insert(
        "INSERT INTO jobs(printer,nozzle,filament,brick_layers,model_name,status,overrides,effective_overrides,"
        "model_id,placed,overprint) VALUES(?,?,?,FALSE,?, 'queued', '{}', '{}',?,TRUE,?) RETURNING id",
        (body.printer, body.nozzle, colours[0].filament, name, m["id"], json.dumps(rec)))
    d = st.s.data_dir / "jobs" / str(jid)
    d.mkdir(parents=True, exist_ok=True)
    mp = d / name
    op.write_3mf(mp, [(c.part, keep[c.part] + shift, k) for k, c in enumerate(colours, 1)], name=Path(name).stem)
    st.db.execute("UPDATE jobs SET model_path=? WHERE id=?", (str(mp), jid))
    st.queue.submit(jid)
    log.info("overprint job %d: model %d on %s, %s, by %s", jid, m["id"], body.printer,
             " > ".join(f"{c.part}:{c.filament}" for c in colours), actor)
    return jid, public(res)


@router.post("/api/overprint/jobs", status_code=202)
def r_create(body: OverprintBody, request: Request):
    """Check the plan and queue the overprint slice (one job; the colour plan is kept in job.overprint). When it is
    done the G-code prints the colours in order with a swap between them (FILAMENT_SWAP COLOR=<part>-<filament>:
    uckprint pauses for it). The job's filament is the first colour's."""
    st = request.app.state
    jid, res = create_job(st, body, identity.user_label(identity.request_user(request)))
    return {**st.job_view(st, jid), "check": res}


MAX_RESLICES = 2  # allow_partial: slices again without the pieces the G-code check found colliding, at most this often


def _hard(regions: list, graze: float) -> list:
    return [g for g in regions if not (g.culprit in NOZZLE and g.worst >= -graze)]


def _drop_hit_pieces(model: Path, hits: dict[str, list], rec: dict) -> bool:
    """allow_partial after the G-code check: rewrite the job's 3MF without the pieces whose X/Y box meets a colliding
    region (bed coordinates, as the slice). Returns whether anything was left out."""
    parts = op.read_parts(model.read_bytes())
    kept, changed = [], False
    for k, part in enumerate(parts):
        boxes = hits.get(part.name) or []
        if not boxes:
            kept.append((part.name, part.tris))
            continue
        keep = []
        for n, piece in enumerate(op.pieces(part.tris), 1):
            v = piece.reshape(-1, 3)
            lo, hi = v.min(0), v.max(0)
            if any(g.x_min <= hi[0] + 0.5 and g.x_max >= lo[0] - 0.5 and g.y_min <= hi[1] + 0.5 and
                   g.y_max >= lo[1] - 0.5 for g in boxes):
                off = rec.get("offset_mm") or [0, 0, 0]
                rec["dropped"].append({"part": part.name, "piece": n, "after": "gcode",
                                       "x_min": round(float(lo[0] - off[0]), 2), "y_min": round(float(lo[1] - off[1]), 2),
                                       "x_max": round(float(hi[0] - off[0]), 2), "y_max": round(float(hi[1] - off[1]), 2),
                                       "worst_mm": round(min(g.worst for g in boxes), 2)})
                changed = True
            else:
                keep.append(piece)
        if keep:
            kept.append((part.name, np.concatenate(keep)))
    if changed:
        rec["colours"] = [c for c in rec["colours"] if c["part"] in {n for n, _ in kept}]
        order = {c["part"]: k for k, c in enumerate(rec["colours"], 1)}
        op.write_3mf(model, [(n, t, order[n]) for n, t in kept if n in order], name=model.stem)
    return changed


def process(q, job: dict):
    """The slice worker's part (jobs.JobQueue): slice all parts with one filament per slot, turn the G-code into colour
    phases and check every overlay phase from the G-code. With allow_partial, pieces that collide there are left out
    and the parts sliced again. Returns (settings_sha256, SliceResult), or None after failing the job."""
    from .engine.base import SliceError, SliceRequest
    from .profiles import ProfileError, deep_merge

    jid = job["id"]
    rec = json.loads(job["overprint"])
    graze = float(rec.get("graze_mm", GRAZE_MM))
    job_dir = q.data_dir / "jobs" / str(jid)
    model = Path(job["model_path"])
    for attempt in range(MAX_RESLICES + 1):
        colours = rec["colours"]
        try:
            profs = [q.profiles.resolve(job["printer"], job["nozzle"], c["filament"], False) for c in colours]
        except ProfileError as e:
            return q._fail(jid, str(e))
        prof = profs[0]
        req = SliceRequest(model, job_dir / "out", prof, dict(SLICE_OVERRIDES), keep_position=True,
                           extra_filaments=[p.filament for p in profs[1:]])
        settings_sha = catalog.write_settings(job_dir, prof.machine, deep_merge(prof.process, SLICE_OVERRIDES),
                                              prof.filament)
        (job_dir / "filaments.json").write_text(json.dumps([p.filament for p in profs]))
        for old in (job_dir / "out").glob("*.gcode"):
            old.unlink()
        try:
            res = q.engine.slice(req)
        except SliceError as e:
            return q._fail(jid, str(e))
        try:
            th = toolhead_for(job["printer"], rec.get("toolhead") or {})
            text = res.gcode_path.read_text()
            present = op.split_tools(text).tools()
            order = [k for k in range(len(colours)) if k in present]
            labels = {k: (c["part"], c["filament"]) for k, c in enumerate(colours)}
            phased, phases = op.make_phased_program(text, th, job["printer"], order=order, labels=labels,
                                                    line_width=float(job["nozzle"]) * 1.125)
        except HTTPException as e:
            return q._fail(jid, str(e.detail))
        except (ValueError, StopIteration, OSError) as e:
            return q._fail(jid, f"cannot turn the slice into colour phases: {e or type(e).__name__}")
        views, bad, hits = [], [], {}
        for ph in phases:
            c = colours[ph.tool]
            v = {"part": c["part"], "filament": c["filament"], "layers": ph.layers, "lifted_travels": ph.lifted,
                 "ok": True, "min_clearance_mm": None, "regions": []}
            if ph.report is not None:
                r = ph.report
                hard = _hard(r.regions, graze)
                v.update(ok=not hard, grazes=len(r.regions) - len(hard),
                         min_clearance_mm=round(r.min_clearance, 2) if math.isfinite(r.min_clearance) else None,
                         regions=[{**_region(g, c["part"], 0), "lines": list(g.lines)} for g in hard[:MAX_REGIONS]])
                if hard:
                    bad.append(f"{c['part']}: " + "; ".join(g.describe() for g in hard[:5]))
                    hits[c["part"]] = hard
            views.append(v)
        rec["phases"] = views
        rec["swaps"] = sum(1 for ln in phased.splitlines() if ln.startswith(op.SWAP_COMMAND + " "))
        if not bad or not rec.get("allow_partial") or attempt == MAX_RESLICES:
            break
        if not _drop_hit_pieces(model, hits, rec) or len(rec["colours"]) < 2:
            break
        log.info("overprint job %d: G-code check found collisions; slicing again without those pieces", jid)
    q.db.execute("UPDATE jobs SET overprint=? WHERE id=?", (json.dumps(rec), jid))
    if bad:
        return q._fail(jid, "the G-code check found collisions (print those pieces separately): " + " | ".join(bad))
    res.gcode_path.write_text(phased)
    return settings_sha, res
