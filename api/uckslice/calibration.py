"""Calibration REST API: list the benchmarks, start a run (a catalog model in "Calibration" + a slice job that carries
the sweep), and summarize what each printer/nozzle/filament has learned. See docs/calibration.md."""
import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from . import benchmarks, catalog
from .auth import identity
from .job_options import prepare
from .profiles import ProfileError

router = APIRouter(tags=["calibration"])
FOLDER = "Calibration"


class RunBody(BaseModel):
    printer: str
    nozzle: str
    filament: str
    params: dict[str, float] | None = None


def calibration_folder(db) -> int:
    row = db.one("SELECT id FROM folders WHERE parent_id IS NULL AND lower(name)=lower(?)", (FOLDER,))
    return row["id"] if row else catalog.create_folder(db, FOLDER, None)["id"]


def _printer(st, pid: str) -> dict:
    if pid not in st.printers:
        raise HTTPException(422, "unknown printer")
    return {**st.printers[pid], "id": pid}


def start_run(request: Request, key: str, printer: str, nozzle: str, filament: str, params: dict | None,
              actor: str | None) -> int:
    """Generate the benchmark model, catalog it under Calibration, and queue its slice job. Returns the job id."""
    st = request.app.state
    pr = _printer(st, printer)
    try:
        st.profiles.resolve(printer, nozzle, filament, False)
    except ProfileError as e:
        raise HTTPException(422, str(e))
    try:
        plan, used = benchmarks.make_plan(key, params, pr, nozzle, filament)
    except benchmarks.BenchmarkError as e:
        raise HTTPException(e.status, e.message)
    opts = prepare(request, printer, nozzle, filament, False, json.dumps(plan.overrides), None)
    try:
        m, _ = catalog.add_model_bytes(st.db, st.s.data_dir, benchmarks.stl(plan.mesh, plan.model_name), plan.filename,
                                       name=plan.model_name, folder_id=calibration_folder(st.db),
                                       tags=["calibration", key.replace("_", "-")], actor=actor)
    except catalog.CatalogError as e:
        raise HTTPException(e.status, e.message)
    src = catalog.model_file(st.s.data_dir, m)
    b = benchmarks.get(key)
    return st.insert_job(st, printer, nozzle, filament, False, opts, plan.filename, m["id"], src,
                         benchmark=plan.record(key, used, b.unit))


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


@router.get("/api/benchmarks")
def r_benchmarks(request: Request, printer: str, nozzle: str, filament: str):
    pr = _printer(request.app.state, printer)
    return [b.info(pr, nozzle, filament) for b in benchmarks.BENCHMARKS.values()]


@router.post("/api/benchmarks/{key}/jobs", status_code=201)
def r_run(key: str, body: RunBody, request: Request):
    actor = identity.user_label(identity.request_user(request))
    jid = start_run(request, key, body.printer, body.nozzle, body.filament, body.params, actor)
    return request.app.state.job_view(request.app.state, jid)


@router.get("/api/benchmarks/results")
def r_results(request: Request):
    return results(request.app.state.db)
