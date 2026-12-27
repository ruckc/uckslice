"""Model catalog: models in folders and tags, their G-code versions (slice jobs) with the slicer version and exact
settings used, and a log of prints with what the machine did (outcome) and what a person judged (verdict).

Files are content addressed: <data_dir>/catalog/<sha256>/<filename>; uploading the same bytes again returns the
existing model. Each slice job links to its model (jobs.model_id) and keeps its own copy of the exact input it sliced
(the plate view may re-arrange the model) plus settings.json, the machine/process/filament it was sliced with.

Prints are logged from uckprint's events for jobs uckslice sent (source_ref uckslice:<job id>), reconciled from
GET /jobs on startup and after a resync; people add a verdict and notes, or log a print made elsewhere by hand."""
import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .auth import identity

log = logging.getLogger("uckslice.catalog")

MESH_EXTS = {".stl", ".3mf", ".obj", ".step", ".stp", ".amf"}
# laser designs: vectors (cut / line engrave) and images (raster engrave)
VECTOR_EXTS = {".svg"}
RASTER_EXTS = {".png", ".jpg", ".jpeg"}
MODEL_EXTS = MESH_EXTS | VECTOR_EXTS | RASTER_EXTS


def model_kind(filename: str) -> str:
    """mesh (sliced for FDM), vector or raster (laser designs)."""
    ext = Path(filename).suffix.lower()
    return "vector" if ext in VECTOR_EXTS else "raster" if ext in RASTER_EXTS else "mesh"
MAX_MODEL_BYTES = 200 * 1024 * 1024
ENDED = ("completed", "failed", "cancelled")
TAG_RE = re.compile(r"^[\w][\w .+#/-]{0,39}$")


class CatalogError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# --- files ------------------------------------------------------------------------------------
def catalog_dir(data_dir: Path) -> Path:
    return data_dir / "catalog"


def model_file(data_dir: Path, m: dict) -> Path:
    return catalog_dir(data_dir) / m["sha256"] / m["filename"]


def safe_filename(name: str) -> str:
    name = Path(name or "model.stl").name.strip() or "model.stl"
    if name.startswith("."):
        name = "model" + name
    if Path(name).suffix.lower() not in MODEL_EXTS:
        raise CatalogError(422, f"unsupported model type {Path(name).suffix!r}; expected one of {sorted(MODEL_EXTS)}")
    return name


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)  # same volume: no second copy of a 200 MB model
    except OSError:
        shutil.copyfile(src, dst)


def normalize_tags(tags) -> list[str]:
    out = []
    for t in tags or []:
        t = " ".join(str(t).strip().lower().split())
        if not t:
            continue
        if not TAG_RE.match(t):
            raise CatalogError(422, f"invalid tag {t!r}: letters, digits, space and . + # / - only, at most 40")
        if t not in out:
            out.append(t)
    return out


def add_model_file(db, data_dir: Path, tmp: Path, filename: str, *, name: str | None = None,
                   folder_id: int | None = None, tags=(), actor: str | None = None, internal: bool = False) -> tuple[dict, bool]:
    """`internal`: uckslice cataloging its own generated model (may go in a locked folder). Move an uploaded temp file into the catalog. Returns (model row, created). Same bytes -> the existing model
    (the temp file is discarded and name/folder/tags are left as they are)."""
    filename = safe_filename(filename)
    size = tmp.stat().st_size
    if not size or size > MAX_MODEL_BYTES:
        tmp.unlink(missing_ok=True)
        raise CatalogError(422, "model is empty or larger than 200 MB")
    sha = sha256_file(tmp)
    old = db.one("SELECT * FROM models WHERE sha256=?", (sha,))
    if old:
        dst = model_file(data_dir, old)
        if dst.is_file():
            tmp.unlink(missing_ok=True)
        else:  # same bytes, file lost (e.g. restored database): put it back
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp), dst)
        return old, False
    if folder_id is not None:
        _unlocked_folder(db, folder_id, "given models") if not internal else _folder(db, folder_id)
    tags = normalize_tags(tags)
    dst = catalog_dir(data_dir) / sha / filename
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(tmp), dst)
    mid = db.insert("INSERT INTO models(name,filename,sha256,size_bytes,folder_id,created_by) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT (sha256) DO NOTHING RETURNING id",
                    (name or Path(filename).stem, filename, sha, size, folder_id, actor))
    if mid is None:  # lost a race with an identical upload
        return db.one("SELECT * FROM models WHERE sha256=?", (sha,)), False
    for t in tags:
        db.execute("INSERT INTO model_tags(model_id,tag) VALUES(?,?) ON CONFLICT DO NOTHING", (mid, t))
    return db.one("SELECT * FROM models WHERE id=?", (mid,)), True


def add_model_bytes(db, data_dir: Path, data: bytes, filename: str, **kw) -> tuple[dict, bool]:
    tmp_dir = catalog_dir(data_dir) / ".incoming"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"{os.getpid()}-{hashlib.sha256(data).hexdigest()[:16]}"
    tmp.write_bytes(data)
    return add_model_file(db, data_dir, tmp, filename, **kw)


def save_upload(db, data_dir: Path, upload: UploadFile, **kw) -> tuple[dict, bool]:
    tmp_dir = catalog_dir(data_dir) / ".incoming"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"{os.getpid()}-{os.urandom(8).hex()}"
    n = 0
    with open(tmp, "wb") as f:
        while chunk := upload.file.read(1 << 20):
            n += len(chunk)
            if n > MAX_MODEL_BYTES:
                f.close()
                tmp.unlink(missing_ok=True)
                raise CatalogError(422, "model is larger than 200 MB")
            f.write(chunk)
    return add_model_file(db, data_dir, tmp, upload.filename or "model.stl", **kw)


def backfill(db, data_dir: Path) -> int:
    """Put the models of jobs made before the catalog existed into it (unfiled). Idempotent."""
    n = 0
    for j in db.all("SELECT id, model_name, model_path FROM jobs WHERE model_id IS NULL AND model_path IS NOT NULL"):
        p = Path(j["model_path"])
        if not p.is_file():
            continue
        tmp_dir = catalog_dir(data_dir) / ".incoming"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f"backfill-{j['id']}"
        shutil.copyfile(p, tmp)
        try:
            m, _ = add_model_file(db, data_dir, tmp, j["model_name"] or p.name)
        except CatalogError as e:
            log.warning("job %s: model not catalogued: %s", j["id"], e.message)
            continue
        db.execute("UPDATE jobs SET model_id=? WHERE id=?", (m["id"], j["id"]))
        n += 1
    return n


# --- G-code facts -----------------------------------------------------------------------------
GCODE_PATS = {
    "slicer_version": r";\s*generated by\s+(.+?)(?:\s+on\s+\d{4}-\d\d-\d\d.*)?$",
    "estimated_time": r";\s*estimated printing time[^=]*=\s*(.+)",
    "filament_used_mm": r";\s*(?:total )?filament used \[mm\]\s*=\s*(.+)",
    "filament_used_g": r";\s*(?:total )?filament used \[g\]\s*=\s*(.+)",
    "layer_count": r";\s*total layer number:\s*(\d+)",
}


def gcode_facts(path: Path) -> dict:
    """sha256 plus header/footer metadata of a G-code file (one streaming pass, reads at most 400 kB as text)."""
    size = path.stat().st_size
    h = hashlib.sha256()
    with open(path, "rb") as f:
        head = f.read(200_000)
        h.update(head)
        while chunk := f.read(1 << 20):
            h.update(chunk)
        f.seek(max(len(head), size - 200_000))
        tail = f.read()
    text = head.decode("utf-8", "replace") + "\n" + tail.decode("utf-8", "replace")
    meta: dict = {"size_bytes": size}
    for k, pat in GCODE_PATS.items():
        if m := re.search(pat, text, re.I | re.M):
            meta[k] = m.group(1).strip()
    return {"sha256": h.hexdigest(), "meta": meta}


def write_settings(job_dir: Path, machine: dict, process: dict, filament: dict) -> str:
    """Record the exact settings a job was sliced with; returns their sha256 (canonical JSON)."""
    doc = {"machine": machine, "process": process, "filament": filament}
    raw = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "settings.json").write_text(raw)
    return hashlib.sha256(raw.encode()).hexdigest()


# --- folders ----------------------------------------------------------------------------------
def _folder(db, fid: int) -> dict:
    f = db.one("SELECT * FROM folders WHERE id=?", (fid,))
    if not f:
        raise CatalogError(404, f"no folder {fid}")
    return f


def _unlocked_folder(db, fid: int, what: str = "changed") -> dict:
    f = _folder(db, fid)
    if f.get("locked"):
        raise CatalogError(403, f"the {f['name']} folder is managed by uckslice and can't be {what}")
    return f


def _unlocked_model(m: dict) -> dict:
    if m.get("benchmark"):
        raise CatalogError(403, "calibration models are generated by uckslice and can't be edited")
    return m


def folder_path(db, fid: int | None) -> list[dict]:
    out, seen = [], set()
    while fid is not None and fid not in seen:
        seen.add(fid)
        f = db.one("SELECT id, name, parent_id FROM folders WHERE id=?", (fid,))
        if not f:
            break
        out.insert(0, {"id": f["id"], "name": f["name"]})
        fid = f["parent_id"]
    return out


def folder_tree(db) -> list[dict]:
    rows = db.all("SELECT f.id, f.name, f.parent_id, f.locked, (SELECT count(*) FROM models m WHERE m.folder_id=f.id) AS models "
                  "FROM folders f ORDER BY lower(f.name)")
    nodes = {r["id"]: {**r, "children": []} for r in rows}
    roots = []
    for r in rows:
        (nodes[r["parent_id"]]["children"] if r["parent_id"] in nodes else roots).append(nodes[r["id"]])
    return roots


def _check_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not name or len(name) > 80 or "/" in name:
        raise CatalogError(422, "folder name must be 1-80 characters without '/'")
    return name


def create_folder(db, name: str, parent_id: int | None) -> dict:
    name = _check_name(name)
    if parent_id is not None:
        _unlocked_folder(db, parent_id, "given subfolders")
    if db.one("SELECT id FROM folders WHERE COALESCE(parent_id,0)=? AND lower(name)=lower(?)", (parent_id or 0, name)):
        raise CatalogError(409, f"a folder named {name!r} already exists there")
    fid = db.insert("INSERT INTO folders(name,parent_id) VALUES(?,?) RETURNING id", (name, parent_id))
    return _folder(db, fid)


def update_folder(db, fid: int, name: str | None, parent_id: int | None, move: bool) -> dict:
    f = _unlocked_folder(db, fid)
    name = _check_name(name) if name is not None else f["name"]
    parent = parent_id if move else f["parent_id"]
    if parent is not None:
        _unlocked_folder(db, parent, "given subfolders")
        if fid in [p["id"] for p in folder_path(db, parent)]:
            raise CatalogError(422, "a folder cannot move into itself or one of its subfolders")
    clash = db.one("SELECT id FROM folders WHERE COALESCE(parent_id,0)=? AND lower(name)=lower(?) AND id<>?",
                   (parent or 0, name, fid))
    if clash:
        raise CatalogError(409, f"a folder named {name!r} already exists there")
    db.execute("UPDATE folders SET name=?, parent_id=? WHERE id=?", (name, parent, fid))
    return _folder(db, fid)


def delete_folder(db, fid: int) -> None:
    """Delete a folder. Nothing in it is deleted: its models and subfolders move up to its parent (or Unfiled and
    the top level). A subfolder whose name the parent already has is a 409: rename one of them first."""
    f = _unlocked_folder(db, fid, "deleted")
    parent = f["parent_id"]
    for sub in db.all("SELECT name FROM folders WHERE parent_id=?", (fid,)):
        if db.one("SELECT id FROM folders WHERE COALESCE(parent_id,0)=? AND lower(name)=lower(?) AND id<>?",
                  (parent or 0, sub["name"], fid)):
            raise CatalogError(409, f"can't move subfolder {sub['name']!r} up: the parent already has a folder with "
                                    "that name; rename one of them first")
    with db.transaction() as tx:
        tx.execute("UPDATE models SET folder_id=?, updated_at=now() WHERE folder_id=?", (parent, fid))
        tx.execute("UPDATE folders SET parent_id=? WHERE parent_id=?", (parent, fid))
        tx.execute("DELETE FROM folders WHERE id=?", (fid,))


def subfolder_ids(db, fid: int) -> list[int]:
    ids, todo = [], [fid]
    while todo:
        cur = todo.pop()
        ids.append(cur)
        todo += [r["id"] for r in db.all("SELECT id FROM folders WHERE parent_id=?", (cur,))]
    return ids


# --- models -----------------------------------------------------------------------------------
STATS_SQL = ("SELECT count(*) AS prints, "
             "count(*) FILTER (WHERE verdict='success') AS successes, "
             "count(*) FILTER (WHERE verdict='failure' OR (verdict IS NULL AND outcome='failed')) AS failures, "
             "count(*) FILTER (WHERE verdict IS NULL AND outcome IN ('completed','cancelled')) AS unjudged, "
             "max(COALESCE(ended_at, started_at, created_at)) AS last_printed FROM prints WHERE {col}=?")


def _stats(db, col: str, val) -> dict:
    return db.one(STATS_SQL.format(col=col), (val,))


def model_view(db, m: dict) -> dict:
    return {**{k: m[k] for k in ("id", "name", "filename", "sha256", "size_bytes", "folder_id", "notes",
                                 "created_by", "created_at", "updated_at")}, "benchmark": m.get("benchmark"),
            "kind": model_kind(m["filename"]),
            "tags": [r["tag"] for r in db.all("SELECT tag FROM model_tags WHERE model_id=? ORDER BY tag", (m["id"],))],
            "folder_path": folder_path(db, m["folder_id"]),
            "versions": db.one("SELECT count(*) AS n FROM jobs WHERE model_id=? AND status='done'", (m["id"],))["n"],
            "stats": _stats(db, "model_id", m["id"])}


def get_model(db, mid: int) -> dict:
    m = db.one("SELECT * FROM models WHERE id=?", (mid,))
    if not m:
        raise CatalogError(404, f"no model {mid}")
    return m


def list_models(db, folder_id: int | None = None, recursive: bool = False, unfiled: bool = False,
                tags: list[str] | None = None, q: str | None = None, limit: int = 500) -> list[dict]:
    where, args = [], []
    if unfiled:
        where.append("m.folder_id IS NULL")
    elif folder_id is not None:
        ids = subfolder_ids(db, folder_id) if recursive else [folder_id]
        where.append("m.folder_id IN (" + ",".join("?" * len(ids)) + ")")
        args += ids
    for t in normalize_tags(tags):
        where.append("EXISTS (SELECT 1 FROM model_tags t WHERE t.model_id=m.id AND t.tag=?)")
        args.append(t)
    if q:
        where.append("(m.name ILIKE ? OR m.filename ILIKE ? OR m.notes ILIKE ? OR "
                     "EXISTS (SELECT 1 FROM model_tags t WHERE t.model_id=m.id AND t.tag ILIKE ?))")
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args += [like] * 4
    sql = "SELECT m.* FROM models m" + (" WHERE " + " AND ".join(where) if where else "") + \
          " ORDER BY m.updated_at DESC, m.id DESC LIMIT ?"
    return [model_view(db, m) for m in db.all(sql, (*args, max(1, min(limit, 1000))))]


def all_tags(db) -> list[dict]:
    return db.all("SELECT tag, count(*) AS models FROM model_tags GROUP BY tag ORDER BY tag")


def update_model(db, mid: int, fields: dict) -> dict:
    m = _unlocked_model(get_model(db, mid))
    if m["folder_id"] is not None and "folder_id" in fields and fields["folder_id"] != m["folder_id"]:
        _unlocked_folder(db, m["folder_id"], "emptied")
    sets, args = [], []
    if "name" in fields:
        name = " ".join((fields["name"] or "").split())
        if not name or len(name) > 200:
            raise CatalogError(422, "name must be 1-200 characters")
        sets.append("name=?"); args.append(name)
    if "folder_id" in fields:
        if fields["folder_id"] is not None:
            _unlocked_folder(db, fields["folder_id"], "given models")
        sets.append("folder_id=?"); args.append(fields["folder_id"])
    if "notes" in fields:
        sets.append("notes=?"); args.append((fields["notes"] or "")[:10_000] or None)
    if "tags" in fields:
        tags = normalize_tags(fields["tags"])
        with db.transaction() as tx:
            tx.execute("DELETE FROM model_tags WHERE model_id=?", (mid,))
            for t in tags:
                tx.execute("INSERT INTO model_tags(model_id,tag) VALUES(?,?)", (mid, t))
    sets.append("updated_at=now()")
    db.execute(f"UPDATE models SET {', '.join(sets)} WHERE id=?", (*args, mid))
    return model_view(db, get_model(db, mid))


def delete_model(db, data_dir: Path, mid: int, force: bool = False) -> None:
    """`force`: uckslice itself removing a generated calibration model nothing uses."""
    m = get_model(db, mid)
    if not force:
        _unlocked_model(m)
    db.execute("DELETE FROM prints WHERE model_id=?", (mid,))  # the print log goes with the model
    db.execute("UPDATE jobs SET model_id=NULL WHERE model_id=?", (mid,))
    db.execute("DELETE FROM models WHERE id=?", (mid,))
    shutil.rmtree(catalog_dir(data_dir) / m["sha256"], ignore_errors=True)


def version_view(db, j: dict) -> dict:
    return {"job_id": j["id"], "status": j["status"], "created_at": j["created_at"], "finished_at": j["finished_at"],
            "printer": j["printer"], "nozzle": j["nozzle"], "filament": j["filament"],
            "brick_layers": bool(j["brick_layers"]), "derived_profile": j["derived_profile"],
            "overrides": json.loads(j["effective_overrides"] or "{}"),
            "slicer_version": j["slicer_version"], "engine_image": j["engine_image"],
            "settings_sha256": j["settings_sha256"], "gcode_sha256": j["gcode_sha256"],
            "gcode": json.loads(j["gcode_meta"] or "{}"), "send_status": j["send_status"],
            "benchmark": benchmark_view(j.get("benchmark")),
            "stats": _stats(db, "job_id", j["id"])}


def benchmark_view(raw: str | None) -> dict | None:
    """A job's calibration run as the UI needs it: which benchmark, its parameters and sections (not the G-code edit)."""
    if not raw:
        return None
    b = json.loads(raw)
    return {k: b.get(k) for k in ("key", "params", "unit", "sections")}


def model_detail(db, mid: int) -> dict:
    m = model_view(db, get_model(db, mid))
    m["gcode_versions"] = [version_view(db, j) for j in
                           db.all("SELECT * FROM jobs WHERE model_id=? ORDER BY id DESC", (mid,))]
    m["prints"] = db.all("SELECT * FROM prints WHERE model_id=? ORDER BY COALESCE(started_at, created_at) DESC, id DESC",
                         (mid,))
    return m


# --- prints -----------------------------------------------------------------------------------
def _job_for_ref(db, source_ref: str | None) -> dict | None:
    if source_ref and source_ref.startswith("uckslice:") and source_ref[9:].isdigit():
        return db.one("SELECT id, model_id, printer FROM jobs WHERE id=?", (int(source_ref[9:]),))
    return None


def record_uckprint_state(db, uckprint_job_id: str, printer: str, source_ref: str | None, to: str,
                          at: str | None = None, end_reason: str | None = None) -> dict | None:
    """Log a print of a uckslice job from a uckprint job.state change: a row appears when it starts printing and gets
    its outcome when it ends. Other jobs (not from uckslice) and states before printing are ignored."""
    if to not in ("printing",) + ENDED:
        return None
    j = _job_for_ref(db, source_ref)
    if not j:
        return None
    row = db.one("SELECT * FROM prints WHERE uckprint_job_id=?", (uckprint_job_id,))
    if to == "printing":
        if row:
            return row
        db.execute("INSERT INTO prints(model_id,job_id,printer,uckprint_job_id,outcome,started_at) "
                   "VALUES(?,?,?,?, 'printing', COALESCE(?::timestamptz, now())) ON CONFLICT (uckprint_job_id) DO NOTHING",
                   (j["model_id"], j["id"], printer, uckprint_job_id, at))
    elif row:
        if row["outcome"] == "printing":
            db.execute("UPDATE prints SET outcome=?, ended_at=COALESCE(?::timestamptz, now()), end_reason=?, "
                       "updated_at=now() WHERE id=?", (to, at, end_reason, row["id"]))
    else:  # missed the start (e.g. cancelled before we saw it print)
        db.execute("INSERT INTO prints(model_id,job_id,printer,uckprint_job_id,outcome,ended_at,end_reason) "
                   "VALUES(?,?,?,?,?, COALESCE(?::timestamptz, now()), ?) ON CONFLICT (uckprint_job_id) DO NOTHING",
                   (j["model_id"], j["id"], printer, uckprint_job_id, to, at, end_reason))
    return db.one("SELECT * FROM prints WHERE uckprint_job_id=?", (uckprint_job_id,))


def record_uckprint_job(db, job: dict) -> dict | None:
    """Reconcile one uckprint Job (GET /jobs) into the log; only jobs that reached printing count."""
    src = job.get("source") or {}
    if src.get("system") != "uckslice" or not job.get("started_at"):
        return None
    ref = f"uckslice:{src.get('ref')}"
    record_uckprint_state(db, job["id"], job.get("printer"), ref, "printing", job.get("started_at"))
    if job.get("state") in ENDED:
        return record_uckprint_state(db, job["id"], job.get("printer"), ref, job["state"], job.get("ended_at"),
                                     job.get("end_reason") or job.get("error"))
    return db.one("SELECT * FROM prints WHERE uckprint_job_id=?", (job["id"],))


def judge_print(db, pid: int, fields: dict, actor: str | None) -> dict:
    p = db.one("SELECT * FROM prints WHERE id=?", (pid,))
    if not p:
        raise CatalogError(404, f"no print {pid}")
    sets, args = [], []
    if "verdict" in fields:
        if fields["verdict"] not in ("success", "failure", None):
            raise CatalogError(422, "verdict must be success, failure or null")
        sets.append("verdict=?"); args.append(fields["verdict"])
    if "notes" in fields:
        sets.append("notes=?"); args.append((fields["notes"] or "")[:10_000] or None)
    if "pick" in fields:
        pick = fields["pick"]
        if pick is not None:
            j = db.one("SELECT benchmark FROM jobs WHERE id=?", (p["job_id"],)) if p["job_id"] else None
            values = [s["value"] for s in (json.loads(j["benchmark"]) if j and j["benchmark"] else {}).get("sections", [])
                      if s.get("value") is not None]
            if not values:
                raise CatalogError(422, "this print is not of a benchmark with values to pick from")
            if not any(abs(v - pick) < 1e-9 for v in values):
                raise CatalogError(422, f"pick must be one of the sections' values: {values}")
        sets.append("pick=?"); args.append(pick)
    if p["source"] == "manual" and "outcome" in fields:
        if fields["outcome"] not in ENDED:
            raise CatalogError(422, f"outcome must be one of {ENDED}")
        sets.append("outcome=?"); args.append(fields["outcome"])
    if sets:
        sets += ["logged_by=?", "updated_at=now()"]
        args.append(actor)
        db.execute(f"UPDATE prints SET {', '.join(sets)} WHERE id=?", (*args, pid))
    return db.one("SELECT * FROM prints WHERE id=?", (pid,))


def log_manual_print(db, model_id: int, job_id: int | None, printer: str, outcome: str, verdict: str | None,
                     notes: str | None, printed_at: str | None, actor: str | None) -> dict:
    get_model(db, model_id)
    if outcome not in ENDED:
        raise CatalogError(422, f"outcome must be one of {ENDED}")
    if verdict not in ("success", "failure", None):
        raise CatalogError(422, "verdict must be success, failure or null")
    if job_id is not None:
        j = db.one("SELECT model_id, printer FROM jobs WHERE id=?", (job_id,))
        if not j or j["model_id"] != model_id:
            raise CatalogError(422, f"job {job_id} is not a G-code version of model {model_id}")
    pid = db.insert("INSERT INTO prints(model_id,job_id,printer,outcome,verdict,notes,source,started_at,ended_at,"
                    "logged_by) VALUES(?,?,?,?,?,?, 'manual', COALESCE(?::timestamptz, now()), "
                    "COALESCE(?::timestamptz, now()), ?) RETURNING id",
                    (model_id, job_id, printer, outcome, verdict, notes, printed_at, printed_at, actor))
    return db.one("SELECT * FROM prints WHERE id=?", (pid,))


# --- REST ---------------------------------------------------------------------------------------
router = APIRouter(tags=["catalog"])


def _http(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except CatalogError as e:
        raise HTTPException(e.status, e.message)


def _actor(request: Request) -> str | None:
    return identity.user_label(identity.request_user(request))


class FolderBody(BaseModel):
    name: str
    parent_id: int | None = None


class FolderPatch(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    move: bool = False  # parent_id applies only when move=true (null = top level)


class ModelPatch(BaseModel):
    name: str | None = None
    folder_id: int | None = None
    tags: list[str] | None = None
    notes: str | None = None


class PrintPatch(BaseModel):
    verdict: Literal["success", "failure"] | None = None
    notes: str | None = None
    pick: float | None = None  # benchmark prints: the value of the best section
    outcome: Literal["completed", "failed", "cancelled"] | None = None


class ManualPrint(BaseModel):
    job_id: int | None = None
    printer: str
    outcome: Literal["completed", "failed", "cancelled"]
    verdict: Literal["success", "failure"] | None = None
    notes: str | None = None
    printed_at: str | None = None  # ISO-8601; default now


@router.get("/api/folders")
def r_folders(request: Request):
    db = request.app.state.db
    return {"folders": folder_tree(db),
            "unfiled": db.one("SELECT count(*) AS n FROM models WHERE folder_id IS NULL")["n"],
            "total": db.one("SELECT count(*) AS n FROM models")["n"]}


@router.post("/api/folders", status_code=201)
def r_create_folder(body: FolderBody, request: Request):
    return _http(create_folder, request.app.state.db, body.name, body.parent_id)


@router.patch("/api/folders/{fid}")
def r_update_folder(fid: int, body: FolderPatch, request: Request):
    return _http(update_folder, request.app.state.db, fid, body.name, body.parent_id, body.move)


@router.delete("/api/folders/{fid}", status_code=204)
def r_delete_folder(fid: int, request: Request):
    _http(delete_folder, request.app.state.db, fid)


@router.get("/api/tags")
def r_tags(request: Request):
    return all_tags(request.app.state.db)


@router.get("/api/models")
def r_models(request: Request, folder_id: int | None = None, recursive: bool = False, unfiled: bool = False,
             tag: list[str] | None = Query(None), q: str | None = None, limit: int = 500):
    return _http(list_models, request.app.state.db, folder_id, recursive, unfiled, tag, q, limit)


@router.post("/api/models", status_code=201)
def r_upload_model(request: Request, file: UploadFile = File(...),
                   name: str | None = Form(None), folder_id: int | None = Form(None), tags: str | None = Form(None)):
    st = request.app.state
    tag_list = [t for t in (tags or "").split(",") if t.strip()]
    m, created = _http(save_upload, st.db, st.s.data_dir, file, name=name, folder_id=folder_id, tags=tag_list,
                       actor=_actor(request))
    return {**model_view(st.db, m), "created": created}


@router.get("/api/models/{mid}")
def r_model(mid: int, request: Request):
    return _http(model_detail, request.app.state.db, mid)


@router.patch("/api/models/{mid}")
def r_update_model(mid: int, body: ModelPatch, request: Request):
    return _http(update_model, request.app.state.db, mid, body.model_dump(exclude_unset=True))


@router.delete("/api/models/{mid}", status_code=204)
def r_delete_model(mid: int, request: Request):
    st = request.app.state
    _http(delete_model, st.db, st.s.data_dir, mid)


@router.get("/api/models/{mid}/file")
def r_model_file(mid: int, request: Request):
    st = request.app.state
    m = _http(get_model, st.db, mid)
    p = model_file(st.s.data_dir, m)
    if not p.is_file():
        raise HTTPException(404, "model file is gone")
    return FileResponse(p, media_type="application/octet-stream", filename=m["filename"])


@router.get("/api/models/{mid}/mesh")
def r_model_mesh(mid: int, request: Request):
    """The model as a mesh the browser can draw: the file itself for STL/3MF/OBJ, a converted STL for STEP and AMF
    (see meshconv). 422 for laser designs."""
    from . import meshconv
    st = request.app.state
    m = _http(get_model, st.db, mid)
    if model_kind(m["filename"]) != "mesh":
        raise HTTPException(422, "a laser design has no mesh")
    p = model_file(st.s.data_dir, m)
    if not p.is_file():
        raise HTTPException(404, "model file is gone")
    if not meshconv.needs_conversion(m["filename"]):
        return FileResponse(p, media_type="application/octet-stream", filename=m["filename"])
    try:
        out = meshconv.cached_stl(st.s.data_dir, m["sha256"], p)
    except meshconv.MeshError as e:
        raise HTTPException(422, str(e))
    return FileResponse(out, media_type="model/stl", filename=Path(m["filename"]).stem + ".stl")


@router.get("/api/models/{mid}/thumbnail")
def r_model_thumbnail(mid: int, request: Request):
    """A small PNG of the model (3D models drawn from the front-left, raster designs scaled down), made on first use
    and cached per file hash. 422 for SVG designs (the browser draws the file) and files that can't be drawn."""
    from . import thumbnails
    st = request.app.state
    m = _http(get_model, st.db, mid)
    p = model_file(st.s.data_dir, m)
    if not p.is_file():
        raise HTTPException(404, "model file is gone")
    etag = f'"{m["sha256"][:32]}"'
    if request.headers.get("if-none-match") == etag:
        from fastapi import Response
        return Response(status_code=304, headers={"ETag": etag})
    try:
        out = thumbnails.cached_thumbnail(st.s.data_dir, m["sha256"], p, model_kind(m["filename"]))
    except thumbnails.ThumbError as e:
        raise HTTPException(422, str(e))
    return FileResponse(out, media_type="image/png",
                        headers={"ETag": etag, "Cache-Control": "private, max-age=86400"})


@router.post("/api/models/{mid}/prints", status_code=201)
def r_log_print(mid: int, body: ManualPrint, request: Request):
    st = request.app.state
    if body.printer not in st.printers:
        raise HTTPException(422, "unknown printer")
    return _http(log_manual_print, st.db, mid, body.job_id, body.printer, body.outcome, body.verdict, body.notes,
                 body.printed_at, _actor(request))


@router.patch("/api/prints/{pid}")
def r_judge_print(pid: int, body: PrintPatch, request: Request):
    return _http(judge_print, request.app.state.db, pid, body.model_dump(exclude_unset=True), _actor(request))


@router.delete("/api/prints/{pid}", status_code=204)
def r_delete_print(pid: int, request: Request):
    db = request.app.state.db
    if not db.execute("DELETE FROM prints WHERE id=? AND (source='manual' OR (outcome IN ('failed','cancelled') "
                      "AND verdict IS DISTINCT FROM 'success'))",
                      (pid,)):
        raise HTTPException(409, "only failed or cancelled prints (not judged a success) and manual entries can be deleted")


@router.get("/api/jobs/{jid}/settings")
def r_job_settings(jid: int, request: Request):
    st = request.app.state
    if not st.db.one("SELECT id FROM jobs WHERE id=?", (jid,)):
        raise HTTPException(404, "no such job")
    p = st.s.data_dir / "jobs" / str(jid) / "settings.json"
    if not p.is_file():
        raise HTTPException(404, "no settings recorded for this job (sliced before the catalog existed)")
    return FileResponse(p, media_type="application/json", filename=f"job-{jid}-settings.json")
