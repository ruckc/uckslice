"""Laser jobs: G-code generated from a catalog design (SVG: vector cut / line engrave; PNG/JPEG: raster engrave) with a
material preset, for a printer with a laser toolhead. A laser job is a G-code version of its design like a slice
job of a model, sent to uckprint held, with requirements.tool=laser. See docs/laser.md."""
import hashlib
import io
import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import catalog, laser
from .auth import identity

log = logging.getLogger("uckslice.laser")
router = APIRouter(tags=["laser"])
GENERATOR = "uckslice laser"


@lru_cache(maxsize=4)
def _presets(path: str, mtime: float) -> dict:
    data = yaml.safe_load(Path(path).read_text()) or {}
    return {"status": data.get("_status"), "presets": data.get("presets") or []}


def presets(profiles_dir: Path) -> dict:
    p = profiles_dir / "laser" / "materials.yaml"
    if not p.is_file():
        return {"status": None, "presets": []}
    return _presets(str(p), p.stat().st_mtime)


class LaserBody(BaseModel):
    model_id: int
    printer: str
    preset: str | None = None
    # overrides of the preset (or the whole setting without one)
    power_pct: float | None = Field(None, ge=0, le=100)
    speed: float | None = Field(None, gt=0, le=20000)
    passes: int | None = Field(None, ge=1, le=50)
    line_interval: float | None = Field(None, ge=0.02, le=2)
    levels: int | None = Field(None, ge=0, le=256)
    z: float | None = Field(None, ge=0, le=400)
    # placement on the work origin
    anchor: Literal["center", "bottom-left"] = "center"
    rot_z: float = 0  # vector only
    scale: float = Field(1, gt=0, le=100)  # vector only
    width_mm: float | None = Field(None, gt=0, le=1000)  # raster only; default from the image's DPI


def _printer(st, pid: str) -> dict:
    p = st.printers.get(pid)
    if p is None:
        raise HTTPException(422, "unknown printer")
    if "laser" not in (p.get("tools") or ["fdm"]):
        raise HTTPException(422, f"{p['name']} has no laser toolhead")
    return p


def _area(p: dict) -> tuple[float, float]:
    a = (p.get("laser") or {}).get("area") or p["bed"]
    return float(a["x"]), float(a["y"])


def _raster_width(data: bytes, area: tuple[float, float]) -> float:
    """The image's own size at its DPI (default 100 mm wide), shrunk to fit the work area."""
    from PIL import Image
    try:
        img = Image.open(io.BytesIO(data))
    except Exception as e:
        raise laser.LaserError(f"not a readable image: {e}") from e
    dpi = (img.info.get("dpi") or (0, 0))[0]
    w = img.width / dpi * 25.4 if dpi and dpi > 1 else 100.0
    h = w * img.height / img.width
    k = min(1.0, area[0] / w, area[1] / h)
    return round(w * k, 2)


def generate(st, body: LaserBody) -> tuple[str, dict, dict]:
    """(G-code, the job's laser record, the model row) for this design, printer and settings."""
    p = _printer(st, body.printer)
    try:
        m = catalog.get_model(st.db, body.model_id)
    except catalog.CatalogError as e:
        raise HTTPException(422 if e.status == 404 else e.status, e.message)
    kind = catalog.model_kind(m["filename"])
    if kind == "mesh":
        raise HTTPException(422, f"model {m['id']} is a 3D model, not a laser design (SVG, PNG or JPEG)")
    if kind == "cnc":
        raise HTTPException(422, f"model {m['id']} is a CNC toolpath, not a laser design: make a CNC job")
    f = catalog.model_file(st.s.data_dir, m)
    if not f.is_file():
        raise HTTPException(409, f"the file of model {m['id']} is missing")
    base: dict = {}
    preset = None
    if body.preset:
        preset = next((x for x in presets(st.s.profiles_dir)["presets"] if x.get("id") == body.preset), None)
        if preset is None:
            raise HTTPException(422, f"unknown laser preset {body.preset!r}")
        if preset.get("mode") and preset["mode"] != kind:
            raise HTTPException(422, f"preset {preset['name']!r} is for {preset['mode']} designs; this one is {kind}")
        base = {k: preset[k] for k in ("power_pct", "speed", "passes", "line_interval", "levels") if k in preset}
    over = {k: v for k, v in body.model_dump(include={"power_pct", "speed", "passes", "line_interval", "levels", "z"})
            .items() if v is not None}
    params = laser.LaserParams(**{**base, **over})
    area = _area(p)
    data = f.read_bytes()
    try:
        params.check()
        if kind == "vector":
            polys = laser.place_polylines(laser.svg_polylines(data), area, body.anchor, body.rot_z, body.scale)
            gcode = laser.vector_gcode(polys, params, body.anchor)
            placement = {"anchor": body.anchor, "rot_z": body.rot_z, "scale": body.scale}
        else:
            width = body.width_mm or _raster_width(data, area)
            gcode = laser.raster_gcode(data, params, area, width, body.anchor)
            placement = {"anchor": body.anchor, "width_mm": width}
    except laser.LaserError as e:
        raise HTTPException(422, str(e))
    summary = laser.summarize(gcode)
    rec = {"mode": kind, "preset": preset and {"id": preset["id"], "name": preset["name"]},
           "laser_w": preset.get("laser_w") if preset else None,
           "params": {k: getattr(params, k) for k in ("power_pct", "speed", "passes", "line_interval", "levels", "z")},
           **placement, "summary": {k: v for k, v in summary.items() if k not in ("segments", "truncated")}}
    return gcode, rec, m


def _fmt_time(s: int) -> str:
    h, rest = divmod(int(s), 3600)
    return f"{h}h {rest // 60}m" if h else f"{rest // 60}m {rest % 60}s"


@router.get("/api/laser/presets")
def r_presets(request: Request):
    """Material presets (starting points; `status` unverified until burned on our machine)."""
    return presets(request.app.state.s.profiles_dir)


@router.post("/api/laser/preview")
def r_preview(body: LaserBody, request: Request):
    """What a laser job with these settings would do: burn segments [x0, y0, x1, y1, power 0-1] relative to the work
    origin, size, lengths and estimated time. Nothing is saved or sent."""
    gcode, rec, _ = generate(request.app.state, body)
    return {**laser.summarize(gcode), "mode": rec["mode"], "params": rec["params"],
            "area": _area(request.app.state.printers[body.printer])}


def create_job(st, body: LaserBody, actor: str | None) -> int:
    """Generate the G-code and keep it as a version of the design (a done job, tool=laser). Returns the job id."""
    gcode, rec, m = generate(st, body)
    data = gcode.encode()
    s = rec["summary"]
    meta = {"estimated_time": _fmt_time(s["estimated_s"]), "size_mm": s["size_mm"], "burn_mm": s["burn_mm"]}
    name = m["filename"]
    jid = st.db.insert(
        "INSERT INTO jobs(printer,brick_layers,model_name,status,model_id,tool,laser,overrides,effective_overrides,"
        "slicer_version,gcode_sha256,gcode_meta,finished_at) VALUES(?,FALSE,?, 'done',?, 'laser',?, '{}', '{}',?,?,?,"
        "now()) RETURNING id",
        (body.printer, name, m["id"], json.dumps(rec), GENERATOR, hashlib.sha256(data).hexdigest(), json.dumps(meta)))
    d = st.s.data_dir / "jobs" / str(jid)
    d.mkdir(parents=True, exist_ok=True)
    catalog.link_or_copy(catalog.model_file(st.s.data_dir, m), d / name)
    g = d / (Path(name).stem + ".gcode")
    g.write_bytes(data)
    st.db.execute("UPDATE jobs SET model_path=?, gcode_path=? WHERE id=?", (str(d / name), str(g), jid))
    log.info("laser job %d: model %d on %s by %s", jid, m["id"], body.printer, actor)
    return jid


@router.post("/api/laser/jobs", status_code=201)
def r_create(body: LaserBody, request: Request):
    """Generate the G-code and keep it as a version of the design. Send it with POST /api/jobs/{id}/send: uckprint
    holds it, and it starts only when released at the machine."""
    st = request.app.state
    jid = create_job(st, body, identity.user_label(identity.request_user(request)))
    return st.job_view(st, jid)
