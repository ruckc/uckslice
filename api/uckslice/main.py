import json
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from fastapi.responses import FileResponse
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from . import auth, notify, octoprint, push
from .config import Settings
from .crypto import SecretBox
from .db import DB
from .engine.base import EngineAdapter
from .engine.orca import OrcaAdapter
from .job_options import decorate_job, prepare as prepare_job_options
from .jobs import JobQueue
from .mcp import mount_mcp
from .printer_status import router as status_router
from .octoprint_events import OctoPrintWatcher
from .profile_editor import EditorError, ProfileEditor
from .profiles import ProfileStore
from .settings_api import router as settings_router
from .derived import router as derived_router


class PrinterUpdate(BaseModel):
    octoprint_url: str | None = None
    api_key: str | None = None  # write-only; never returned


class FragmentBody(BaseModel):
    content: dict


class DraftBody(BaseModel):
    drafts: dict[str, dict] = {}  # unsaved fragment edits to overlay for preview


class ResendRequest(BaseModel):
    printer: str


def create_app(settings: Settings | None = None, engine: EngineAdapter | None = None,
               auth_config: auth.AuthConfig | None = None) -> FastAPI:
    s = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s.data_dir.mkdir(parents=True, exist_ok=True)
        app.state.s = s
        app.state.db = DB(s.data_dir / "uckslice.db")
        app.state.box = SecretBox(s.secret_key, s.secret_file)
        app.state.printers = {p["id"]: p for p in yaml.safe_load(s.printers_file.read_text())["printers"]}
        app.state.profiles = ProfileStore(s.profiles_dir, s.profiles_override_dir)
        app.state.editor = ProfileEditor(s.profiles_dir, s.profiles_override_dir or s.data_dir / "profiles")
        eng = engine or OrcaAdapter(s.orca_bin, s.orca_xvfb)
        app.state.queue = JobQueue(app.state.db, eng, app.state.profiles, s.data_dir)
        app.state.push = push.build_service(app.state.db, s.data_dir)
        app.state.queue.notifier = app.state.push
        notify.set_service(app.state.push)
        app.state.watcher = OctoPrintWatcher.from_env(app.state.db, app.state.box, app.state.printers, app.state.push)
        app.state.queue.start()
        app.state.watcher.start()
        yield
        app.state.watcher.stop()
        app.state.queue.stop()
        app.state.push.close()

    app = FastAPI(title="uckslice", lifespan=lifespan)
    app.include_router(push.router)
    app.include_router(settings_router)  # /api/settings/*  (#22)
    app.include_router(derived_router)  # /api/derived-profiles/*  (#23)
    app.include_router(status_router)  # /api/printers/{id}/status  (#25)

    def printer_view(st, pid):
        p = st.printers[pid]
        cfg = st.db.one("SELECT * FROM printer_cfg WHERE id=?", (pid,)) or {}
        return {"id": pid, "name": p["name"], "bed": p["bed"], "nozzles": p.get("nozzles", []),
                "octoprint_url": cfg.get("octoprint_url") or p.get("octoprint_url"),
                "public_path": p.get("public_path"),  # browser link to the OctoPrint UI (via the reverse proxy)
                "public_url": p.get("public_url"),  # optional absolute link; the UI prefers it over public_path
                "has_api_key": bool(cfg.get("api_key_enc"))}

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

    @app.put("/api/printers/{pid}")
    def update_printer(body: PrinterUpdate, request: Request, pid: str = Depends(get_printer)):
        st = request.app.state
        cur = st.db.one("SELECT * FROM printer_cfg WHERE id=?", (pid,)) or {}
        url = body.octoprint_url if body.octoprint_url is not None else cur.get("octoprint_url")
        enc = st.box.encrypt(body.api_key) if body.api_key else cur.get("api_key_enc")
        st.db.execute("INSERT INTO printer_cfg(id,octoprint_url,api_key_enc) VALUES(?,?,?) "
                      "ON CONFLICT(id) DO UPDATE SET octoprint_url=excluded.octoprint_url, "
                      "api_key_enc=excluded.api_key_enc", (pid, url, enc))
        return printer_view(st, pid)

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
    def create_job(request: Request, model: UploadFile = File(...), printer: str = Form(...),
                   nozzle: str = Form(...), filament: str = Form(...), brick_layers: bool = Form(False),
                   overrides: str | None = Form(None), derived_profile: str | None = Form(None)):
        st = request.app.state
        if printer not in st.printers:
            raise HTTPException(422, "unknown printer")
        opts = prepare_job_options(request, printer, nozzle, filament, brick_layers, overrides, derived_profile)
        brick_layers = opts["brick"]
        name = Path(model.filename or "model.stl").name
        cur = st.db.execute("INSERT INTO jobs(printer,nozzle,filament,brick_layers,model_name,status,overrides,"
                            "derived_profile,effective_overrides) VALUES(?,?,?,?,?, 'queued',?,?,?)",
                            (printer, nozzle, filament, int(brick_layers), name, json.dumps(opts["overrides"]),
                             opts["derived_profile"], json.dumps(opts["effective"])))
        jid = cur.lastrowid
        d = st.s.data_dir / "jobs" / str(jid)
        d.mkdir(parents=True, exist_ok=True)
        mp = d / name
        with open(mp, "wb") as f:
            while chunk := model.file.read(1 << 20):
                f.write(chunk)
        st.db.execute("UPDATE jobs SET model_path=? WHERE id=?", (str(mp), jid))
        st.queue.submit(jid)
        return job_view(st, jid)

    def job_view(st, jid):
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j:
            raise HTTPException(404, "no such job")
        for k in ("model_path", "gcode_path"):
            j.pop(k)
        j["brick_layers"] = bool(j["brick_layers"])
        j["sent"] = bool(j["sent"])
        return decorate_job(j)

    @app.get("/api/jobs")
    def list_jobs(request: Request):
        st = request.app.state
        return [job_view(st, r["id"]) for r in st.db.all("SELECT id FROM jobs ORDER BY id DESC")]

    @app.get("/api/jobs/{jid}")
    def get_job(jid: int, request: Request):
        return job_view(request.app.state, jid)

    def push_to_printer(st, j, pid):
        """Upload a finished job's G-code to a printer's OctoPrint: select=true, print=false ALWAYS."""
        if j["status"] != "done" or not j["gcode_path"] or not Path(j["gcode_path"]).is_file():
            raise HTTPException(409, f"job is {j['status']}, not done")
        cfg = st.db.one("SELECT * FROM printer_cfg WHERE id=?", (pid,)) or {}
        url = cfg.get("octoprint_url") or st.printers[pid].get("octoprint_url")
        if not cfg.get("api_key_enc") or not url:
            raise HTTPException(409, "printer has no OctoPrint URL/API key configured")
        key = st.box.decrypt(cfg["api_key_enc"])
        try:
            octoprint.upload_gcode(url, key, Path(j["gcode_path"]), Path(j["model_name"]).stem + ".gcode")
        except octoprint.OctoPrintError as e:
            raise HTTPException(502, str(e))
        st.db.execute("UPDATE jobs SET sent=1 WHERE id=?", (j["id"],))
        st.push.notify("upload_done", f"Uploaded to {st.printers[pid]['name']}",
                       f"{j['model_name']} is selected; start it on OctoPrint.", "/jobs", f"upload-{j['id']}")

    def raw_job(st, jid):
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not j:
            raise HTTPException(404, "no such job")
        return j

    @app.post("/api/jobs/{jid}/send")
    def send_job(jid: int, request: Request):
        st = request.app.state
        j = raw_job(st, jid)
        if j["status"] != "done":
            raise HTTPException(409, f"job is {j['status']}, not done")
        push_to_printer(st, j, j["printer"])
        return job_view(st, jid)

    @app.post("/api/jobs/{jid}/resend")
    def resend_job(jid: int, body: ResendRequest, request: Request):
        st = request.app.state
        j = raw_job(st, jid)
        if body.printer not in st.printers:
            raise HTTPException(422, "unknown printer")
        push_to_printer(st, j, body.printer)
        return job_view(st, jid)

    @app.get("/api/jobs/{jid}/gcode")
    def job_gcode(jid: int, request: Request):
        j = raw_job(request.app.state, jid)
        if j["status"] != "done" or not j["gcode_path"]:
            raise HTTPException(409, f"job is {j['status']}, not done")
        p = Path(j["gcode_path"])
        if not p.is_file():
            raise HTTPException(404, "G-code file is gone")
        return FileResponse(p, media_type="text/plain", filename=Path(j["model_name"]).stem + ".gcode")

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
        st.db.execute("DELETE FROM jobs WHERE id=?", (jid,))  # a queued job is skipped by the worker
        shutil.rmtree(st.s.data_dir / "jobs" / str(jid), ignore_errors=True)

    auth.install(app, auth_config)  # refuses to start unless OIDC is fully configured (docs/auth.md)
    app.state.mcp = mount_mcp(app)  # /mcp (bearer-gated MCP server) + /api/tokens
    return app


def app_factory() -> FastAPI:
    return create_app()
