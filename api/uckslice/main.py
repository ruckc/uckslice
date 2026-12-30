import json
import logging
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from fastapi.responses import FileResponse
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from . import auth, calibration, camera, catalog, cnc_api, firmware, laser_api, notify, overprint_api, push, readiness
from .auth import identity
from .config import Settings
from .db import DB
from .engine.base import EngineAdapter
from .engine.orca import OrcaAdapter
from .job_options import decorate_job, prepare as prepare_job_options
from .jobs import JobQueue
from .send_queue import SendError, SendQueue
from .mcp import mount_mcp
from .printer_status import router as status_router
from .uckprint import Uckprint, UckprintError
from . import controls, timelapse
from .uckprint_events import UckprintWatcher
from .profile_editor import EditorError, ProfileEditor
from .profiles import ProfileStore
from .settings_api import router as settings_router
from .derived import router as derived_router

log = logging.getLogger("uckslice")


class FragmentBody(BaseModel):
    content: dict


class DraftBody(BaseModel):
    drafts: dict[str, dict] = {}  # unsaved fragment edits to overlay for preview


class ResendRequest(BaseModel):
    printer: str | None = None  # the job's own printer (the only one it can go to); kept for older clients


class PrintRequest(BaseModel):
    # the person confirmed at the printer: bed clear, the job's filament loaded and its nozzle fitted
    confirm: bool = False
    # a layer timelapse (printers whose firmware has the TIMELAPSE_FRAME macro, see timelapse.py); None: the global
    # setting (GET/PUT /api/settings/timelapse), applied only where the printer can
    timelapse: bool | None = None


class TimelapseSetting(BaseModel):
    always: bool


class PrinterAction(BaseModel):
    action: str  # pause | resume | cancel (the printer's current job)


BLOCKED = {  # uckprint's blocked_reason for a queued job that is not starting yet
    "needs_reset": "the printer isn't marked ready (bed clear, filament and nozzle)",
    "filament_mismatch": "the loaded filament doesn't match this job ({filament})",
    "nozzle_mismatch": "the fitted nozzle doesn't match this job ({nozzle} mm)",
    "printer_busy": "the printer is busy with another job",
    "printer_offline": "the printer is offline",
    "queue_paused": "the printer's queue is paused",
    "tool_mismatch": "the mounted toolhead or the declared bit doesn't match this job",
    "door_open": "the enclosure door is open",
    "sequence_order": "an earlier file of this part hasn't finished yet",
    "sequence_in_progress": "another part's files are part-way through: finish or cancel them first",
}


ACTIVE_UJ = ("queued", "starting", "printing", "pausing", "paused", "cancelling")


def queued_count(p: dict) -> int:
    """Jobs waiting in uckprint's queue for a printer (its `queue.length`)."""
    q = p.get("queue") or {}
    return int(q.get("length") or 0)


def print_message(state: str, reason: str | None, blocked: str | None, j: dict, name: str) -> str:
    """One sentence for the person: what the print is doing, and why when it isn't."""
    if state in ("queued", "held"):
        if state == "held":
            return f"Uploaded to {name}; waiting to be started."
        why = BLOCKED.get(blocked or "", (blocked or "").replace("_", " ")).format(
            filament=(j.get("filament") or "").upper(), nozzle=j.get("nozzle"))
        return f"Waiting on {name}: {why}." if why else f"Queued on {name}; starting…"
    if state == "starting":
        return f"Starting on {name}…"
    if state in ("printing", "pausing"):
        return f"Printing on {name}."
    if state == "paused":
        return f"Paused on {name}."
    if state == "completed":
        return f"Finished on {name}."
    again = " Fix the cause, then mark the printer ready again before the next print."
    if state == "failed":
        return (f"Failed on {name}: {reason}." if reason else f"Failed on {name}; uckprint gave no reason.") + again
    if state == "cancelled":
        return f"Cancelled on {name}{f': {reason}' if reason else ''}." + again
    return f"{name}: {state}"


def create_app(settings: Settings | None = None, engine: EngineAdapter | None = None,
               auth_config: auth.AuthConfig | None = None) -> FastAPI:
    s = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s.data_dir.mkdir(parents=True, exist_ok=True)
        app.state.s = s
        app.state.db = DB(s.database_url)
        app.state.uckprint = Uckprint(s.uckprint_url, s.uckprint_token)
        app.state.printers = {p["id"]: p for p in yaml.safe_load(s.printers_file.read_text())["printers"]}
        if n := catalog.backfill(app.state.db, s.data_dir):  # jobs from before the catalog
            log.info("catalogued the models of %d earlier jobs", n)
        if s.seed_benchmarks and (n := calibration.seed(app.state.db, s.data_dir, app.state.printers)):
            log.info("added %d calibration benchmark models to the catalog", n)
        app.state.profiles = ProfileStore(s.profiles_dir, s.profiles_override_dir)
        app.state.editor = ProfileEditor(s.profiles_dir, s.profiles_override_dir or s.data_dir / "profiles")
        eng = engine or OrcaAdapter(s.orca_bin, s.orca_xvfb)
        app.state.queue = JobQueue(app.state.db, eng, app.state.profiles, s.data_dir)
        app.state.push = push.build_service(app.state.db, s.data_dir)
        app.state.queue.notifier = app.state.push
        notify.set_service(app.state.push)
        app.state.watcher = UckprintWatcher(app.state.db, app.state.uckprint, app.state.printers, app.state.push,
                                            enabled=s.uckprint_events)
        app.state.sender = SendQueue(app.state.db, app.state.uckprint, app.state.printers, s.public_url)
        app.state.sender.notifier = app.state.push
        app.state.queue.start()
        app.state.timelapse = timelapse.Renderer(app.state.db, app.state.uckprint, s.data_dir)
        app.state.watcher.renderer = app.state.timelapse
        app.state.sender.start()
        app.state.watcher.start()
        yield
        app.state.watcher.stop()
        app.state.sender.stop()
        app.state.queue.stop()
        app.state.db.close()
        app.state.push.close()

    app = FastAPI(title="uckslice", lifespan=lifespan)
    app.include_router(push.router)
    app.include_router(settings_router)  # /api/settings/*  (#22)
    app.include_router(derived_router)  # /api/derived-profiles/*  (#23)
    app.include_router(status_router)  # /api/printers/{id}/status  (#25)
    app.include_router(controls.router)  # /api/printers/{id}/control, /gcode, /console, /queue/pause|resume
    app.include_router(catalog.router)  # /api/models, /api/folders, /api/tags, /api/prints
    app.include_router(camera.router)  # /api/cameras/* (relayed from uckprint)
    app.include_router(firmware.router)  # /api/firmware/* (relayed from uckprint)
    app.include_router(calibration.router)  # /api/benchmarks/*
    app.include_router(laser_api.router)  # /api/laser/*
    app.include_router(cnc_api.router)  # /api/cnc/*
    app.include_router(overprint_api.router)  # /api/overprint/*

    def last_filament(st, pid):
        """What the printer last printed (else what was last sliced for it): the slicer's and readiness' default."""
        r = st.db.one("SELECT j.filament FROM prints p JOIN jobs j ON j.id = p.job_id WHERE p.printer=? "
                      "AND j.filament IS NOT NULL AND COALESCE(j.tool, 'fdm') = 'fdm' "
                      "ORDER BY COALESCE(p.started_at, p.created_at) DESC, p.id DESC LIMIT 1", (pid,)) \
            or st.db.one("SELECT filament FROM jobs WHERE printer=? AND filament IS NOT NULL "
                         "AND COALESCE(tool, 'fdm') = 'fdm' ORDER BY id DESC LIMIT 1", (pid,))
        return r["filament"] if r else None

    def printer_view(st, pid):
        p = st.printers[pid]
        return {"id": pid, "name": p["name"], "bed": p["bed"], "nozzles": p.get("nozzles", []),
                "tools": p.get("tools") or ["fdm"], "laser": p.get("laser"), "cnc": p.get("cnc"), "last_filament": last_filament(st, pid)}

    def get_printer(request: Request, pid: str):
        if pid not in request.app.state.printers:
            raise HTTPException(404, "unknown printer")
        return pid

    @app.get("/api/printers")
    def list_printers(request: Request):
        st = request.app.state
        return [printer_view(st, pid) for pid in st.printers]

    @app.get("/api/printers/{pid}")
    def printer(request: Request, pid: str = Depends(get_printer)):
        return printer_view(request.app.state, pid)

    @app.get("/api/profiles")
    def profiles(request: Request):
        return request.app.state.profiles.listing()

    def editor_call(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except EditorError as e:
            raise HTTPException(e.status, {"message": str(e), "errors": e.details})

    @app.get("/api/profiles/fragments")
    def list_fragments(request: Request):
        return editor_call(request.app.state.editor.list)

    @app.post("/api/profiles/validate-compose")
    def validate_compose(request: Request, printer: str, nozzle: str, filament: str, brick: bool = False,
                         body: DraftBody | None = None):
        ed = request.app.state.editor
        return editor_call(ed.validate_compose, printer, nozzle, filament, brick, body.drafts if body else None)

    @app.get("/api/profiles/fragments/{frag_id:path}")
    def get_fragment(frag_id: str, request: Request):
        return editor_call(request.app.state.editor.get, frag_id)

    @app.put("/api/profiles/fragments/{frag_id:path}")
    def put_fragment(frag_id: str, body: FragmentBody, request: Request):
        return editor_call(request.app.state.editor.put, frag_id, body.content)

    @app.delete("/api/profiles/fragments/{frag_id:path}")
    def revert_fragment(frag_id: str, request: Request):
        return editor_call(request.app.state.editor.revert, frag_id)

    @app.post("/api/jobs", status_code=202)
    def create_job(request: Request, model: UploadFile | None = File(None), model_id: int | None = Form(None),
                   printer: str = Form(...), nozzle: str = Form(...), filament: str = Form(...),
                   brick_layers: bool = Form(True), overrides: str | None = Form(None),
                   derived_profile: str | None = Form(None), placed: bool = Form(False)):
        """Slice a model. Give `model` (an upload; catalogued, same bytes = same catalog model), `model_id` (slice the
        catalog file), or both (slice the upload, e.g. the plate's arrangement, as a version of catalog model
        `model_id`). `placed`: the upload is already where it should print (the plate's bed coordinates), so the
        slicer keeps its position instead of centering it."""
        st = request.app.state
        if printer not in st.printers:
            raise HTTPException(422, "unknown printer")
        if model is None and model_id is None:
            raise HTTPException(422, "give a model file or a model_id")
        if model is not None and catalog.model_kind(model.filename or "") != "mesh":
            raise HTTPException(422, "that is a laser design or CNC file, not a 3D model: make a laser job "
                                     "(POST /api/laser/jobs) or a CNC job (POST /api/cnc/jobs)")
        opts = prepare_job_options(request, printer, nozzle, filament, brick_layers, overrides, derived_profile)
        brick_layers = opts["brick"]
        actor = identity.user_label(identity.request_user(request))
        src = None  # catalog file to link into the job, when the job slices it unchanged
        try:
            if model_id is not None:
                cm = catalog.get_model(st.db, model_id)
                if catalog.model_kind(cm["filename"]) != "mesh":
                    raise HTTPException(422, f"model {model_id} is a laser design or CNC file, not a 3D model: make "
                                             "a laser job (POST /api/laser/jobs) or a CNC job (POST /api/cnc/jobs)")
                if model is None:
                    src = catalog.model_file(st.s.data_dir, cm)
                    if not src.is_file():
                        raise HTTPException(409, f"the file of model {model_id} is missing")
            else:
                cm, _ = catalog.save_upload(st.db, st.s.data_dir, model, actor=actor)
                src = catalog.model_file(st.s.data_dir, cm)
            name = catalog.safe_filename(model.filename if model is not None and model_id is not None else cm["filename"])
        except catalog.CatalogError as e:
            raise HTTPException(422 if e.status == 404 else e.status, e.message)
        jid = insert_job(st, printer, nozzle, filament, brick_layers, opts, name, cm["id"], src,
                         None if src is not None else model.file, placed=placed and model is not None)
        return job_view(st, jid)

    def insert_job(st, printer, nozzle, filament, brick_layers, opts, name, model_id, src=None, stream=None,
                   benchmark: dict | None = None, placed: bool = False) -> int:
        """Queue a slice job of catalog model `model_id`: link the catalog file `src` into the job, or write `stream`
        (an upload of the plate's arrangement)."""
        jid = st.db.insert("INSERT INTO jobs(printer,nozzle,filament,brick_layers,model_name,status,overrides,"
                           "derived_profile,effective_overrides,model_id,benchmark,placed) "
                           "VALUES(?,?,?,?,?, 'queued',?,?,?,?,?,?) RETURNING id",
                           (printer, nozzle, filament, bool(brick_layers), name, json.dumps(opts["overrides"]),
                            opts["derived_profile"], json.dumps(opts["effective"]), model_id,
                            json.dumps(benchmark) if benchmark else None, bool(placed or benchmark)))
        d = st.s.data_dir / "jobs" / str(jid)
        d.mkdir(parents=True, exist_ok=True)
        mp = d / name
        if src is not None:
            catalog.link_or_copy(src, mp)
        else:
            with open(mp, "wb") as f:
                while chunk := stream.read(1 << 20):
                    f.write(chunk)
        st.db.execute("UPDATE jobs SET model_path=? WHERE id=?", (str(mp), jid))
        st.queue.submit(jid)
        return jid

    def job_view(st, jid):
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j:
            raise HTTPException(404, "no such job")
        for k in ("model_path", "gcode_path"):
            j.pop(k)
        j["brick_layers"] = bool(j["brick_layers"])
        j["sent"] = j["send_status"] == "sent"
        return decorate_job(j)

    app.state.insert_job, app.state.job_view = insert_job, job_view  # used by the benchmarks router

    @app.get("/api/jobs")
    def list_jobs(request: Request):
        st = request.app.state
        return [job_view(st, r["id"]) for r in st.db.all("SELECT id FROM jobs ORDER BY id DESC")]

    @app.get("/api/jobs/{jid}")
    def get_job(jid: int, request: Request):
        return job_view(request.app.state, jid)

    def enqueue_send(st, request, jid, pid, start: bool = False, timelapse: bool = False):
        """Validate and queue the send (a HELD uckprint job, or with start one uckprint starts); the worker uploads."""
        try:
            st.sender.enqueue(jid, pid, identity.user_label(identity.request_user(request)), start=start,
                              timelapse=timelapse)
        except SendError as e:
            raise HTTPException(e.status, e.message)

    def raw_job(st, jid):
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j:
            raise HTTPException(404, "no such job")
        return j

    @app.post("/api/jobs/{jid}/send", status_code=202)
    def send_job(jid: int, request: Request):
        st = request.app.state
        j = raw_job(st, jid)
        enqueue_send(st, request, jid, j["printer"])
        return job_view(st, jid)

    @app.post("/api/jobs/{jid}/resend", status_code=202)
    def resend_job(jid: int, body: ResendRequest, request: Request):
        st = request.app.state
        j = raw_job(st, jid)
        enqueue_send(st, request, jid, body.printer or j["printer"])
        return job_view(st, jid)

    # --- print & queue: one Print button whose meaning follows the printer (docs/uckprint.md "Print and queue") ---
    def printer_snapshot(st, pid):
        """uckprint's printer (connection, state, queue) or None when it can't be asked."""
        try:
            return st.uckprint.printer(pid, timeout=5)
        except UckprintError:
            return None

    def current_uj(st, j):
        """The uckprint job this job last became (None: never sent, sent elsewhere, or uckprint dropped it)."""
        if j["send_status"] != "sent" or not j["uckprint_job_id"] or (j["send_printer"] or j["printer"]) != j["printer"]:
            return None
        try:
            return st.uckprint.job(j["uckprint_job_id"])
        except UckprintError as e:
            if e.status == 404:
                return None
            raise HTTPException(502, f"can't reach uckprint: {e.message}")

    def timelapse_ok(p):
        """uckprint reports the macro once connected to Klipper; absent counts as no."""
        return bool(p and ((p.get("firmware") or {}).get("capabilities") or {}).get("timelapse_macro") is True)

    def next_action(j, uj, p, name):
        """What Print does right now: `print` (idle printer, empty queue: confirm the bed and start), `queue` (printer
        busy or others waiting: add to its queue, nothing to confirm yet) or `none` with the reason."""
        if j["status"] != "done":
            return "none", "Not sliced yet"
        if j.get("tool") == "laser":
            return "none", "Laser jobs are started from uckprint after focusing"
        if j["send_status"] in ("queued", "sending"):
            return "none", "Uploading…"
        if uj and uj.get("state") in ACTIVE_UJ:
            return "none", f"{'In the queue' if uj['state'] == 'queued' else uj['state'].capitalize()} on {name}"
        if p is None:
            return "none", f"Can't reach {name}"
        idle = p.get("connection") == "connected" and p.get("state") == "idle"
        return ("print" if idle and not queued_count(p) else "queue"), None

    @app.post("/api/jobs/{jid}/print", status_code=202)
    def print_job(jid: int, body: PrintRequest, request: Request):
        """Print a sliced job, or add it to the printer's queue when the printer is busy. Reuses what uckprint already
        has: releases a held upload, reprints an ended one from its stored file, else uploads."""
        st = request.app.state
        j = raw_job(st, jid)
        pid = j["printer"]
        name = st.printers.get(pid, {}).get("name", pid)
        uj = current_uj(st, j)
        p = printer_snapshot(st, pid)
        action, why = next_action(j, uj, p, name)
        if action == "none":
            raise HTTPException(409, why)
        if body.timelapse and not timelapse_ok(p):
            raise HTTPException(422, f"{name} can't record a timelapse (no camera or no TIMELAPSE_FRAME macro)")
        want_tl = body.timelapse if body.timelapse is not None else (timelapse.always(st.db) and timelapse_ok(p))
        actor = identity.user_label(identity.request_user(request))
        if action == "print":
            if not body.confirm:
                raise HTTPException(422, "confirm that the bed is clear and the job's filament and nozzle are fitted")
            try:
                st.uckprint.set_readiness(pid, {"state": "ready", "filament": j["filament"], "nozzle": j["nozzle"]},
                                          actor=actor)
            except UckprintError as e:
                raise HTTPException(e.status if 400 <= e.status < 500 else 502, e.message)
            readiness.resolve_open(pid, st.db)
        spec = {"hold": False, "require_ready": action == "print"}
        had_frames = bool(uj and (uj.get("metadata") or {}).get("timelapse_frames"))
        try:
            if uj is not None and want_tl != had_frames:
                # uckprint's stored file has (or lacks) the frame marker: upload the G-code again, made to match
                if uj.get("state") == "held":
                    st.uckprint.job_action(uj["id"], {"action": "cancel", "reason": "sent again from uckslice"},
                                           actor=actor)
                uj = None
            if uj is None:
                enqueue_send(st, request, jid, pid, start=True, timelapse=want_tl)
            elif uj.get("state") == "held":
                st.uckprint.patch_job(uj["id"], spec, actor=actor)
            else:  # ended (failed/cancelled/completed): a new uckprint job from the stored file
                new = st.uckprint.reprint(uj["id"], spec, actor=actor)
                st.db.execute("UPDATE jobs SET uckprint_job_id=? WHERE id=?", (new["id"], jid))
        except UckprintError as e:
            why = BLOCKED.get(e.blocked_reason or "")
            raise HTTPException(e.status if 400 <= e.status < 500 else 502,
                                f"{name} won't start it: " + why.format(filament=j["filament"].upper(),
                                                                       nozzle=j["nozzle"]) if why else e.message)
        msg = f"Starting on {name}" if action == "print" else f"Added to {name}'s queue"
        return {**job_view(st, jid), "action": action, "message": msg, "status_url": f"/printers/{pid}"}

    @app.get("/api/jobs/{jid}/print-status")
    def print_status(jid: int, request: Request):
        """Where this job's print stands, in words, and what its Print button does now (`action`)."""
        st = request.app.state
        j = raw_job(st, jid)
        pid = j["send_printer"] or j["printer"]
        name = st.printers.get(pid, {}).get("name", pid)
        p = printer_snapshot(st, j["printer"])
        out = {"printer": pid, "printer_name": name, "status_url": f"/printers/{pid}", "stage": "none",
               "message": None, "printer_state": p and p.get("state")}
        u = None
        if j["send_status"] in ("queued", "sending"):
            out.update(stage="uploading", message=f"Uploading to {name}…")
        elif j["send_status"] == "failed":
            out.update(stage="upload_failed", message=f"Upload to {name} failed: {j['send_error']}")
        elif j["send_status"] == "sent" and j["uckprint_job_id"]:
            try:
                u = st.uckprint.job(j["uckprint_job_id"])
            except UckprintError as e:
                last = st.db.one("SELECT outcome, end_reason FROM prints WHERE job_id=? ORDER BY id DESC LIMIT 1",
                                 (jid,))
                if e.status == 404 and last:  # uckprint forgot it: what the event log recorded
                    out.update(stage=last["outcome"],
                               message=print_message(last["outcome"], last["end_reason"], None, j, name))
                elif e.status != 404:
                    out.update(stage="unknown", message=f"Can't reach uckprint: {e.message}")
        if u:
            state = u.get("state") or "unknown"
            prog = u.get("progress") or {}
            if state == "failed" and not u.get("error"):
                last = next((h for h in reversed(u.get("history") or []) if isinstance(h, dict) and h.get("reason")),
                            None)
                u["error"] = last and last["reason"]
            reason = u.get("error") if state == "failed" else " · ".join(
                x for x in (u.get("end_reason"), f"by {u['ended_by']}" if isinstance(u.get("ended_by"), str) else None)
                if x)
            out.update(stage=state, uckprint_job_id=u.get("id"),
                       message=print_message(state, reason, u.get("blocked_reason"), j, name),
                       blocked_reason=u.get("blocked_reason"), error=u.get("error"), end_reason=u.get("end_reason"),
                       progress={"percent": prog.get("percent"), "time_left_s": prog.get("remaining_s"),
                                 "layer": prog.get("layer")})
        action, why = next_action(j, u if pid == j["printer"] else None, p, name)
        return {**out, "action": action, "action_reason": why, "timelapse_supported": timelapse_ok(p),
                "timelapse_always": timelapse.always(st.db)}

    @app.get("/api/settings/timelapse")
    def get_timelapse_setting(request: Request):
        return {"always": timelapse.always(request.app.state.db)}

    @app.put("/api/settings/timelapse")
    def put_timelapse_setting(body: TimelapseSetting, request: Request):
        timelapse.set_always(request.app.state.db, body.always)
        return {"always": body.always}

    @app.get("/api/printers/{pid}/queue")
    def printer_queue(pid: str, request: Request):
        """uckprint's queue for this printer, first to start first, each linked to its uckslice job when it has one."""
        st = request.app.state
        if pid not in st.printers:
            raise HTTPException(404, "unknown printer")
        try:
            jobs = st.uckprint.jobs_on(pid, "held,queued")  # everything pending, as uckprint counts queue.length
        except UckprintError as e:
            raise HTTPException(502, f"can't reach uckprint: {e.message}")
        out = []
        for u in sorted(jobs, key=lambda u: (u.get("position") or 0, u.get("created_at") or "")):
            src, req = u.get("source") or {}, u.get("requirements") or {}
            ref = src.get("ref") if src.get("system") == "uckslice" else None
            mine = ref and ref.isdigit() and st.db.one("SELECT id, model_id FROM jobs WHERE id=?", (int(ref),))
            out.append({"uckprint_job_id": u["id"], "name": u.get("name"), "filament": req.get("filament"),
                        "nozzle": req.get("nozzle"), "tool": req.get("tool") or "fdm",
                        "blocked_reason": u.get("blocked_reason"), "held": u.get("state") == "held",
                        "job_id": mine["id"] if mine else None, "model_id": mine["model_id"] if mine else None})
        return out

    @app.get("/api/prints/recent")
    def recent_prints(request: Request, limit: int = 30, needs_verdict: bool = False):
        """Past and current prints across printers, newest first, with what is needed to print them again.
        needs_verdict: only finished prints (completed or failed) nobody has judged yet (the dashboard)."""
        where = "WHERE p.verdict IS NULL AND p.outcome IN ('completed', 'failed') " if needs_verdict else ""
        rows = request.app.state.db.all(
            "SELECT p.id, p.job_id, p.model_id, p.printer, p.outcome, p.verdict, p.notes, p.end_reason, p.started_at, "
            "p.ended_at, p.timelapse, COALESCE(j.model_name, m.name) AS model_name, j.filament, j.nozzle, "
            "j.status AS job_status FROM prints p LEFT JOIN jobs j ON j.id = p.job_id "
            "LEFT JOIN models m ON m.id = p.model_id " + where +
            "ORDER BY COALESCE(p.ended_at, p.started_at, p.created_at) DESC LIMIT ?", (max(1, min(limit, 200)),))
        return [dict(r) for r in rows]

    def print_row(st, print_id):
        r = st.db.one("SELECT id, uckprint_job_id, timelapse FROM prints WHERE id=?", (print_id,))
        if not r:
            raise HTTPException(404, "no such print")
        return r

    @app.get("/api/prints/{print_id}/timelapse.mp4")
    def timelapse_video(print_id: int, request: Request):
        st = request.app.state
        r = print_row(st, print_id)
        f = r["uckprint_job_id"] and timelapse.video_path(st.s.data_dir, r["uckprint_job_id"])
        if not f or not f.is_file():
            raise HTTPException(404, "no timelapse video for this print")
        return FileResponse(f, media_type="video/mp4", filename=f"print-{print_id}-timelapse.mp4")

    @app.post("/api/prints/{print_id}/timelapse", status_code=202)
    def timelapse_render(print_id: int, request: Request):
        """Render (again) from the frames uckprint keeps, e.g. after a failed render."""
        st = request.app.state
        r = print_row(st, print_id)
        if not r["uckprint_job_id"] or not st.timelapse.start(r["uckprint_job_id"]):
            raise HTTPException(409, f"timelapse is {r['timelapse'] or 'not recorded'}")
        return {"timelapse": "rendering"}

    @app.delete("/api/printers/{pid}/queue/{ujid}", status_code=204)
    def remove_from_queue(pid: str, ujid: str, request: Request):
        st = request.app.state
        try:
            u = st.uckprint.job(ujid)
            if u.get("printer") != pid or u.get("state") not in ("held", "queued"):
                raise HTTPException(409, "that job is not waiting in this printer's queue")
            st.uckprint.job_action(ujid, {"action": "cancel", "reason": "removed from the queue in uckslice"},
                                   actor=identity.user_label(identity.request_user(request)))
        except UckprintError as e:
            raise HTTPException(e.status if 400 <= e.status < 500 else 502, e.message)

    @app.post("/api/printers/{pid}/start-next", status_code=202)
    def start_next(pid: str, body: PrintRequest, request: Request):
        """The printer is idle with jobs waiting: the person confirms the bed is clear and the next job's filament and
        nozzle are fitted; uckprint then starts it."""
        st = request.app.state
        q = printer_queue(pid, request)
        p = printer_snapshot(st, pid)
        name = st.printers[pid].get("name", pid)
        if not (p and p.get("connection") == "connected" and p.get("state") == "idle"):
            raise HTTPException(409, f"{name} is {(p or {}).get('state') or 'unreachable'}")
        if not q:
            raise HTTPException(409, f"nothing is waiting on {name}")
        nxt = next((x for x in q if not x["held"]), None)  # uckprint skips held jobs
        if nxt is None:
            raise HTTPException(409, f"only held jobs are waiting on {name}")
        if nxt["tool"] != "fdm":
            raise HTTPException(409, "laser and CNC jobs are started from uckprint after focusing")
        if not body.confirm:
            raise HTTPException(422, "confirm that the bed is clear and the job's filament and nozzle are fitted")
        try:
            st.uckprint.set_readiness(pid, {"state": "ready", "filament": nxt["filament"], "nozzle": nxt["nozzle"]},
                                      actor=identity.user_label(identity.request_user(request)))
        except UckprintError as e:
            raise HTTPException(e.status if 400 <= e.status < 500 else 502, e.message)
        readiness.resolve_open(pid, st.db)
        return {"started": nxt}

    @app.post("/api/printers/{pid}/job-action")
    def printer_job_action(pid: str, body: PrinterAction, request: Request):
        """Pause, resume or cancel what the printer is printing now."""
        st = request.app.state
        if pid not in st.printers:
            raise HTTPException(404, "unknown printer")
        if body.action not in ("pause", "resume", "cancel"):
            raise HTTPException(422, "action must be pause, resume or cancel")
        try:
            cur = (st.uckprint.printer(pid, timeout=5).get("current_job") or {}).get("id")
            if not cur:
                raise HTTPException(409, "nothing is printing")
            payload = {"action": body.action, **({"reason": "cancelled in uckslice"} if body.action == "cancel" else {})}
            st.uckprint.job_action(cur, payload, actor=identity.user_label(identity.request_user(request)))
        except UckprintError as e:
            raise HTTPException(e.status if 400 <= e.status < 500 else 502, e.message)
        return {"printer": pid, "action": body.action}

    @app.get("/api/jobs/{jid}/gcode")
    def job_gcode(jid: int, request: Request):
        j = raw_job(request.app.state, jid)
        if j["status"] != "done" or not j["gcode_path"]:
            raise HTTPException(409, f"job is {j['status']}, not done")
        p = Path(j["gcode_path"])
        if not p.is_file():
            raise HTTPException(404, "G-code file is gone")
        return FileResponse(p, media_type="text/plain", filename=Path(j["model_name"]).stem + ".gcode")

    @app.get("/api/jobs/{jid}/model")
    def job_model(jid: int, request: Request):
        """The model this job slices, as a mesh the 3D view can draw (STEP/AMF converted to STL). A placed job's
        mesh is in bed coordinates. 422 for laser jobs (their input is a design)."""
        from . import meshconv
        j = raw_job(request.app.state, jid)
        if j.get("tool") == "laser":
            raise HTTPException(422, "a laser job has no 3D model")
        p = Path(j["model_path"] or "")
        if not j["model_path"] or not p.is_file():
            raise HTTPException(404, "the job's model file is gone")
        if not meshconv.needs_conversion(p.name):
            return FileResponse(p, media_type="application/octet-stream", filename=p.name)
        out = p.with_name(".preview.stl")
        try:
            if not out.is_file():
                meshconv.to_stl(p, out)
        except meshconv.MeshError as e:
            raise HTTPException(422, str(e))
        return FileResponse(out, media_type="model/stl", filename=p.stem + ".stl")

    @app.get("/api/jobs/{jid}/log")
    def job_log(jid: int, request: Request):
        j = raw_job(request.app.state, jid)
        return {"id": jid, "status": j["status"], "error": j["error"], "log": j["log"] or ""}

    @app.delete("/api/jobs/{jid}", status_code=204)
    def delete_job(jid: int, request: Request):
        st = request.app.state
        j = raw_job(st, jid)
        if j["status"] == "slicing":
            raise HTTPException(409, "job is slicing; wait for it to finish")
        if j["send_status"] in ("queued", "sending"):
            raise HTTPException(409, "job is being uploaded; wait for it to finish")
        if j["uckprint_job_id"]:  # waiting in a printer's queue: take it out there too
            try:
                if st.uckprint.job(j["uckprint_job_id"]).get("state") in ("queued", "held"):
                    st.uckprint.job_action(j["uckprint_job_id"], {"action": "cancel",
                                                                  "reason": "job deleted in uckslice"})
            except UckprintError:
                pass  # uckprint gone or forgot it: nothing to take out
        st.db.execute("DELETE FROM prints WHERE job_id=?", (jid,))  # its print records go with it
        st.db.execute("DELETE FROM jobs WHERE id=?", (jid,))  # a queued job is skipped by the worker
        shutil.rmtree(st.s.data_dir / "jobs" / str(jid), ignore_errors=True)

    auth.install(app, auth_config)  # refuses to start unless OIDC is fully configured (docs/auth.md)
    app.state.mcp = mount_mcp(app)  # /mcp (OAuth-gated MCP server) + /api/mcp (connected apps)
    return app


def app_factory() -> FastAPI:
    return create_app()
