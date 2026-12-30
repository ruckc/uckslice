"""Slicing + send-to-printer MCP tools (same data paths as the REST API)."""
import asyncio
import base64
import binascii
import json
import re
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from .. import catalog, readiness
from ..send_queue import SendError
from ..auth.mcp_scopes import current_principal
from .catalog_tools import _call, resolve_folder
from .common import Deps, ann

MAX_MODEL_BYTES = 200 * 1024 * 1024
SEND_WAIT_SECONDS = 60  # how long send_job_to_printer waits for the background upload
MESH_EXTS = {".stl", ".3mf", ".obj", ".step", ".stp"}


def models_dir(st) -> Path:
    """Server-side model references are resolved inside this directory only."""
    return st.s.data_dir / "models"


def job_view(st, jid: int) -> dict:
    j = st.db.one("SELECT * FROM jobs WHERE id=?", (jid,))
    if not j:
        raise ToolError(f"no such job {jid}")
    j.pop("model_path"), j.pop("gcode_path")
    j["brick_layers"] = bool(j["brick_layers"])
    j["sent"] = j["send_status"] == "sent"
    j["gcode_meta"] = json.loads(j["gcode_meta"]) if j.get("gcode_meta") else {}
    return j


def _read_model(st, model_base64: str | None, model_filename: str | None, model_ref: str | None) -> tuple[str, bytes]:
    if bool(model_base64) == bool(model_ref):
        raise ToolError("provide exactly one of model_base64 (with model_filename) or model_ref")
    if model_ref:
        root = models_dir(st).resolve()
        p = (root / model_ref).resolve()
        if root not in p.parents or not p.is_file():
            raise ToolError(f"model_ref {model_ref!r} not found under the server models directory")
        return p.name, p.read_bytes()
    name = Path(model_filename or "").name
    if not name:
        raise ToolError("model_filename is required with model_base64")
    try:
        data = base64.b64decode(model_base64, validate=True)
    except (binascii.Error, ValueError):
        raise ToolError("model_base64 is not valid base64")
    return name, data


def gcode_preview(path: Path) -> dict:
    """Summary of a G-code file: slicer-comment metadata plus layer/feature stats and XY/Z bounding box."""
    size = path.stat().st_size
    meta: dict = {}
    pats = {
        "estimated_time": r";\s*estimated printing time[^=]*=\s*(.+)",
        "filament_used_mm": r";\s*(?:total )?filament used \[mm\]\s*=\s*(.+)",
        "filament_used_g": r";\s*(?:total )?filament used \[g\]\s*=\s*(.+)",
        "filament_cost": r";\s*(?:total )?filament cost\s*=\s*(.+)",
        "slicer_layer_count": r";\s*total layer number:\s*(\d+)",
    }
    with open(path, "rb") as f:
        head = f.read(200_000).decode("utf-8", "replace")
        f.seek(max(0, size - 200_000))
        tail = f.read().decode("utf-8", "replace")
    for k, pat in pats.items():
        m = re.search(pat, head + "\n" + tail, re.I)
        if m:
            meta[k] = m.group(1).strip()
    layers = 0
    feature_moves: dict[str, int] = {}
    feature = None
    x = y = z = None
    lo = [None, None, None]
    hi = [None, None, None]
    layer_z: list[float] = []
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith(";"):
            if line.startswith((";LAYER_CHANGE",)):
                layers += 1
            elif line.startswith(";Z:"):
                try:
                    layer_z.append(float(line[3:]))
                except ValueError:
                    pass
            elif line.startswith(";TYPE:"):
                feature = line[6:].strip()
            continue
        code = line.split(";", 1)[0].split()
        if not code or code[0] not in ("G0", "G1"):
            continue
        vals = {t[0]: t[1:] for t in code[1:] if len(t) > 1}
        try:
            if "X" in vals: x = float(vals["X"])
            if "Y" in vals: y = float(vals["Y"])
            if "Z" in vals: z = float(vals["Z"])
        except ValueError:
            continue
        if "E" in vals and code[0] == "G1" and not vals["E"].startswith("-"):
            feature_moves[feature or "unknown"] = feature_moves.get(feature or "unknown", 0) + 1
            for i, v in enumerate((x, y, z)):
                if v is not None:
                    lo[i] = v if lo[i] is None else min(lo[i], v)
                    hi[i] = v if hi[i] is None else max(hi[i], v)
    bbox = None if None in lo else {"min": dict(zip("xyz", lo)), "max": dict(zip("xyz", hi)),
                                    "size": {a: round(h - l, 3) for a, l, h in zip("xyz", lo, hi)}}
    return {"size_bytes": size, **meta, "layer_count": layers or meta.get("slicer_layer_count"),
            "layer_heights": {"first": layer_z[0], "last": layer_z[-1]} if layer_z else None,
            "extrusion_moves_by_feature": feature_moves, "bounding_box": bbox}


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="List printers", annotations=ann("List printers", read_only=True, idempotent=True))
    async def list_printers() -> list[dict]:
        """List configured printers (id, name, bed size, nozzles, and readiness from uckprint: needs_reset|ready with the
        human-declared loaded filament and nozzle)."""
        st = deps.st
        out = []
        for pid, p in st.printers.items():
            out.append({"id": pid, "name": p["name"], "bed": p["bed"], "nozzles": p.get("nozzles", []),
                        "readiness": await asyncio.to_thread(readiness.get_readiness, pid, st.uckprint)})
        return out

    @mcp.tool(title="List profiles", annotations=ann("List slicing profiles", read_only=True, idempotent=True))
    def list_profiles() -> dict:
        """List valid printer/nozzle/filament ids for submit_slice_job, plus profile fragments and derived profiles."""
        st = deps.st
        out = dict(st.profiles.listing())
        try:
            out["fragments"] = st.editor.list()
        except Exception:
            out["fragments"] = []
        out["derived"] = []  # derived profiles (e.g. tree-support variants) appear here once supported
        return out

    @mcp.tool(title="Upload model",
              annotations=ann("Upload model", destructive=False, idempotent=True, open_world=False))
    def upload_model(model_base64: str, model_filename: str, folder: str | None = None, name: str | None = None,
                     tags: list[str] | None = None, notes: str | None = None) -> dict:
        """Store a model (STL/3MF/OBJ/STEP, an SVG/PNG/JPEG laser design, or a .cnc/.nc CNC toolpath; base64) on the server and in the model
        catalog. Returns model_id and model_ref, either of which submit_slice_job accepts.
        Organize it in the same call: folder is a path like 'Brackets/Garage' (created if missing; '' = unfiled; see
        list_models for the existing tree, and reuse a folder when one fits), name is the catalog name (default: the
        file name), tags replace its tag list, notes its notes. Same bytes = the existing catalog model: it is not
        duplicated, and only the arguments given change it (already_catalogued says so)."""
        st = deps.st
        fname, data = _read_model(st, model_base64, model_filename, None)
        if Path(fname).suffix.lower() not in catalog.MODEL_EXTS:
            raise ToolError(f"unsupported model type; expected one of {sorted(catalog.MODEL_EXTS)}")
        if len(data) > MAX_MODEL_BYTES or not data:
            raise ToolError("model is empty or larger than 200 MB")
        fields: dict = {}
        if folder is not None:
            fields["folder_id"] = resolve_folder(st.db, folder, create=True)
            if fields["folder_id"] is not None:  # refuse before storing anything
                _call(catalog._unlocked_folder, st.db, fields["folder_id"], "given models")
        if name is not None:
            fields["name"] = name
        if tags is not None:
            fields["tags"] = tags
        if notes is not None:
            fields["notes"] = notes
        d = models_dir(st)
        d.mkdir(parents=True, exist_ok=True)
        (d / fname).write_bytes(data)
        try:
            m, created = catalog.add_model_bytes(st.db, st.s.data_dir, data, fname, actor=current_principal()[0])
        except catalog.CatalogError as e:
            raise ToolError(e.message)
        if fields:
            _call(catalog.update_model, st.db, m["id"], fields)
        m = catalog.model_view(st.db, catalog.get_model(st.db, m["id"]))
        return {"model_ref": fname, "model_id": m["id"], "catalog_name": m["name"], "already_catalogued": not created,
                "folder": "/".join(f["name"] for f in m["folder_path"]) or None, "tags": m["tags"],
                "kind": catalog.model_kind(fname), "size_bytes": len(data)}

    @mcp.tool(title="Submit slice job",
              annotations=ann("Submit slice job", destructive=False, idempotent=False, open_world=False))
    def submit_slice_job(printer: str, nozzle: str, filament: str, brick_layers: bool,
                         model_base64: str | None = None, model_filename: str | None = None,
                         model_ref: str | None = None, model_id: int | None = None) -> dict:
        """Queue a slice. ALL options are explicit (no defaults): printer, nozzle, filament, brick_layers.
        Provide the model as model_id (a catalog model, see list_models), model_base64 + model_filename (e.g. part.stl),
        or model_ref (from upload_model). Every slice becomes a G-code version of its catalog model. Returns the job;
        poll with get_job. Does not touch any printer."""
        st = deps.st
        if printer not in st.printers:
            raise ToolError(f"unknown printer {printer!r}; known: {sorted(st.printers)}")
        src = data = None
        try:
            if model_id is not None and not (model_base64 or model_ref):
                cm = catalog.get_model(st.db, model_id)
                name, src = cm["filename"], catalog.model_file(st.s.data_dir, cm)
                if catalog.model_kind(name) != "mesh":
                    raise ToolError(f"model {model_id} is a laser design or CNC file, not a 3D model: use "
                                    "create_laser_job or create_cnc_job")
                if not src.is_file():
                    raise ToolError(f"the file of model {model_id} is missing")
            else:
                name, data = _read_model(st, model_base64, model_filename, model_ref)
                if Path(name).suffix.lower() not in MESH_EXTS:
                    raise ToolError(f"unsupported model type; expected one of {sorted(MESH_EXTS)} (laser designs: "
                                    "create_laser_job)")
                if len(data) > MAX_MODEL_BYTES or not data:
                    raise ToolError("model is empty or larger than 200 MB")
                if model_id is not None:
                    cm = catalog.get_model(st.db, model_id)
                else:
                    cm, _ = catalog.add_model_bytes(st.db, st.s.data_dir, data, name, actor=current_principal()[0])
        except catalog.CatalogError as e:
            raise ToolError(e.message)
        jid = st.db.insert("INSERT INTO jobs(printer,nozzle,filament,brick_layers,model_name,status,model_id) "
                           "VALUES(?,?,?,?,?, 'queued',?) RETURNING id",
                           (printer, nozzle, filament, bool(brick_layers), name, cm["id"]))
        d = st.s.data_dir / "jobs" / str(jid)
        d.mkdir(parents=True, exist_ok=True)
        mp = d / name
        if src is not None:
            catalog.link_or_copy(src, mp)
        else:
            mp.write_bytes(data)
        st.db.execute("UPDATE jobs SET model_path=? WHERE id=?", (str(mp), jid))
        st.queue.submit(jid)
        return job_view(st, jid)

    @mcp.tool(title="Get job", annotations=ann("Get slice job", read_only=True, idempotent=True))
    def get_job(job_id: int, include_log: bool = False) -> dict:
        """Get a slice job's status (queued/slicing/done/failed), options and error. Optionally the slicer log."""
        st = deps.st
        j = job_view(st, job_id)
        if not include_log:
            j.pop("log", None)
        return j

    @mcp.tool(title="List jobs", annotations=ann("List slice jobs", read_only=True, idempotent=True))
    def list_jobs(limit: int = 20) -> list[dict]:
        """List the most recent slice jobs (newest first), without logs."""
        st = deps.st
        limit = max(1, min(limit, 200))
        rows = st.db.all("SELECT id FROM jobs ORDER BY id DESC LIMIT ?", (limit,))
        return [{k: v for k, v in job_view(st, r["id"]).items() if k != "log"} for r in rows]

    @mcp.tool(title="Get G-code preview", annotations=ann("Get G-code preview", read_only=True, idempotent=True))
    def get_gcode_preview(job_id: int) -> dict:
        """Summary of a finished job's G-code: layer count, per-feature extrusion stats, bounding box, print time
        and filament estimates, plus gcode_url to download the full file. No rendering."""
        st = deps.st
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not j:
            raise ToolError(f"no such job {job_id}")
        if j["status"] != "done" or not j["gcode_path"] or not Path(j["gcode_path"]).is_file():
            raise ToolError(f"job is {j['status']}, not done")
        return {"job_id": job_id, "filename": Path(j["model_name"]).stem + ".gcode",
                "gcode_url": f"/api/jobs/{job_id}/gcode", **gcode_preview(Path(j["gcode_path"]))}

    @mcp.tool(title="Send job to printer",
              annotations=ann("Send job G-code to printer (queued on hold, never started)", destructive=False,
                              idempotent=True, open_world=True))
    async def send_job_to_printer(job_id: int, printer: str | None = None) -> dict:
        """Upload a finished job's G-code to uckprint as a HELD job in the printer's queue. This NEVER starts a
        print; use start_print (which needs confirm) for that. Each call makes a new uckprint job. A job goes only to the printer it was sliced for
        (printer, if given, must be that one; to print elsewhere, slice the model again for that printer).
        The upload runs in the background; this waits up to about 60 s and returns send_status
        (sent | failed | sending/queued if still running; check get_job's send_status later)."""
        st = deps.st
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not j:
            raise ToolError(f"no such job {job_id}")
        pid = printer or j["printer"]
        if pid not in st.printers:
            raise ToolError(f"unknown printer {pid!r}; known: {sorted(st.printers)}")
        try:
            st.sender.enqueue(job_id, pid, current_principal()[0])
        except SendError as e:
            raise ToolError(e.message)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SEND_WAIT_SECONDS
        while True:
            row = st.db.one("SELECT send_status, send_error, uckprint_job_id FROM jobs WHERE id=?", (job_id,)) or {}
            if row.get("send_status") not in ("queued", "sending") or loop.time() >= deadline:
                break
            await asyncio.sleep(0.25)
        status = row.get("send_status")
        out = {"job_id": job_id, "printer": pid, "file": Path(j["model_name"]).stem + ".gcode",
               "send_status": status, "send_error": row.get("send_error"),
               "uploaded": status == "sent", "held": status == "sent", "uckprint_job_id": row.get("uckprint_job_id"),
               "printing": False}
        if status in ("queued", "sending"):
            out["note"] = "upload still running in the background; poll get_job for send_status"
        return out
