"""Calibration REST API: list the benchmarks, start a run (a catalog model in "Calibration" + a slice job that carries
the sweep), and summarize what each printer/nozzle/filament has learned. See docs/calibration.md."""
import hashlib
import io
import json
import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from . import benchmarks, catalog
from .auth import identity
from .job_options import prepare
from .profiles import ProfileError

log = logging.getLogger("uckslice.calibration")
router = APIRouter(tags=["calibration"])
FOLDER = "Calibration"


class Placement(BaseModel):
    """Where the plate put the model: its footprint's center on the bed (default: the bed's center) and a turn about
    Z in degrees, counter-clockwise seen from above."""
    x: float | None = None
    y: float | None = None
    rot_z: float = 0


class RunBody(BaseModel):
    printer: str
    nozzle: str
    filament: str
    params: dict[str, float] | None = None
    placement: Placement | None = None


def calibration_folder(db) -> int:
    row = db.one("SELECT id FROM folders WHERE parent_id IS NULL AND lower(name)=lower(?)", (FOLDER,))
    return row["id"] if row else catalog.create_folder(db, FOLDER, None)["id"]


def _printer(st, pid: str) -> dict:
    if pid not in st.printers:
        raise HTTPException(422, "unknown printer")
    return {**st.printers[pid], "id": pid}


def start_run(request: Request, key: str, printer: str, nozzle: str, filament: str, params: dict | None,
              actor: str | None, placement: dict | None = None) -> int:
    """Generate the benchmark model, catalog it under Calibration (centered on the origin, printer-neutral), and queue
    a slice of it placed on this printer's bed (`placement`, default the bed's center). Returns the job id."""
    st = request.app.state
    pr = _printer(st, printer)
    try:
        st.profiles.resolve(printer, nozzle, filament, False)
    except ProfileError as e:
        raise HTTPException(422, str(e))
    try:
        plan, used = benchmarks.make_plan(key, params, pr, nozzle, filament)
        pl = {"x": None, "y": None, "rot_z": 0.0, **{k: v for k, v in (placement or {}).items() if v is not None}}
        placed = benchmarks.place(plan.mesh, pr["bed"], pl["x"], pl["y"], pl["rot_z"])
    except benchmarks.BenchmarkError as e:
        raise HTTPException(e.status, e.message)
    opts = prepare(request, printer, nozzle, filament, False, json.dumps(plan.overrides), None)
    try:
        m, _ = catalog.add_model_bytes(st.db, st.s.data_dir, benchmarks.stl(plan.mesh, plan.model_name), plan.filename,
                                       name=plan.model_name, folder_id=calibration_folder(st.db),
                                       tags=["calibration", key.replace("_", "-")], actor=actor)
    except catalog.CatalogError as e:
        raise HTTPException(e.status, e.message)
    if m.get("benchmark") != key:
        st.db.execute("UPDATE models SET benchmark=? WHERE id=?", (key, m["id"]))
    if plan.post.get("kind") == "flow":
        plan.post["angle"] = pl["rot_z"]
    rec = {**plan.record(key, used, benchmarks.get(key).unit), "placement": pl}
    data = benchmarks.stl(placed, plan.model_name)
    return st.insert_job(st, printer, nozzle, filament, False, opts, plan.filename, m["id"], stream=io.BytesIO(data),
                         benchmark=rec)


def results(db) -> list[dict]:
    """Per printer, nozzle, filament and benchmark: how many prints, the latest, and the latest pick or verdict."""
    rows = db.all("SELECT p.id, p.job_id, p.model_id, p.printer, p.outcome, p.verdict, p.pick, p.notes, "
                  "COALESCE(p.ended_at, p.started_at, p.created_at) AS at, j.nozzle, j.filament, j.benchmark "
                  "FROM prints p JOIN jobs j ON j.id=p.job_id WHERE j.benchmark IS NOT NULL "
                  "ORDER BY COALESCE(p.ended_at, p.started_at, p.created_at) DESC, p.id DESC")
    out: dict[tuple, dict] = {}
    for r in rows:
        b = json.loads(r["benchmark"])
        k = (r["printer"], r["nozzle"], r["filament"], b["key"])
        e = out.setdefault(k, {"printer": k[0], "nozzle": k[1], "filament": k[2], "benchmark": k[3],
                               "unit": b.get("unit") or "", "prints": 0, "last": None, "result": None})
        e["prints"] += 1
        label = next((s["label"] for s in b.get("sections", []) if r["pick"] is not None and s.get("value") is not None
                      and abs(s["value"] - r["pick"]) < 1e-9), None)
        view = {"print_id": r["id"], "job_id": r["job_id"], "model_id": r["model_id"], "at": r["at"],
                "outcome": r["outcome"], "verdict": r["verdict"], "pick": r["pick"], "pick_label": label,
                "notes": r["notes"], "params": b.get("params")}
        e["last"] = e["last"] or view
        if e["result"] is None and (r["pick"] is not None or r["verdict"]):
            e["result"] = view
    return list(out.values())


@router.get("/api/benchmarks/{printer}/{nozzle}/{filament}")
def r_benchmarks(request: Request, printer: str, nozzle: str, filament: str):
    """The benchmarks, with parameters, defaults for this combination and the catalog model to open in the slicer."""
    st = request.app.state
    pr = _printer(st, printer)
    out = []
    for b in benchmarks.BENCHMARKS.values():
        m = _default_model(st.db, st.s.data_dir, b.key, pr, create=True)
        out.append({**b.info(pr, nozzle, filament), "model_id": m["id"] if m else None})
    return out


@router.post("/api/benchmarks/{key}/jobs", status_code=201)
def r_run(key: str, body: RunBody, request: Request):
    actor = identity.user_label(identity.request_user(request))
    jid = start_run(request, key, body.printer, body.nozzle, body.filament, body.params, actor,
                    body.placement.model_dump() if body.placement else None)
    return request.app.state.job_view(request.app.state, jid)


@router.get("/api/benchmarks/results")
def r_results(request: Request):
    return results(request.app.state.db)


def _default_model(db, data_dir, key: str, pr: dict, actor: str | None = None, create: bool = False) -> dict | None:
    """The catalog model of a benchmark with its default parameters (0.4 mm nozzle, PLA) for printer `pr`."""
    plan, _ = benchmarks.make_plan(key, None, pr, "0.4", "pla")
    data = benchmarks.stl(plan.mesh, plan.model_name)
    m = db.one("SELECT * FROM models WHERE sha256=?", (hashlib.sha256(data).hexdigest(),))
    if m is None and create:
        m, _ = catalog.add_model_bytes(db, data_dir, data, plan.filename, name=plan.model_name,
                                       folder_id=calibration_folder(db),
                                       tags=["calibration", key.replace("_", "-")], actor=actor)
    if m is not None and m.get("benchmark") != key:
        db.execute("UPDATE models SET benchmark=? WHERE id=?", (key, m["id"]))
        m = {**m, "benchmark": key}
    return m


def seed(db, data_dir, printers: dict) -> int:
    """Put every benchmark's default model in the catalog (Calibration folder), so it can be browsed and sliced from
    there. Idempotent: same bytes, same model. The models are printer-neutral (centered on the origin), so each
    benchmark has one, except the first layer, whose squares follow each printer's bed. Earlier default models that
    nothing uses any more (no job, no print, e.g. the per-printer copies from before) are removed."""
    n, keep = 0, set()
    for key in benchmarks.BENCHMARKS:
        for pid, p in printers.items():
            before = db.one("SELECT count(*) AS n FROM models")["n"]
            m = _default_model(db, data_dir, key, {**p, "id": pid}, create=True)
            keep.add(m["id"])
            n += db.one("SELECT count(*) AS n FROM models")["n"] - before
    stale = db.all("SELECT id FROM models m WHERE benchmark IS NOT NULL AND folder_id=? "
                   "AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.model_id=m.id) "
                   "AND NOT EXISTS (SELECT 1 FROM prints p WHERE p.model_id=m.id)", (calibration_folder(db),))
    for r in stale:
        if r["id"] not in keep:
            catalog.delete_model(db, data_dir, r["id"])
            log.info("removed unused calibration model %d", r["id"])
    return n
