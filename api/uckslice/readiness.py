"""Per-printer readiness (human-declared) and operator requests.

A model drives prints; humans clear the bed and change filament/nozzle, then declare it here.
Import-safe and dependency-light: call `bind(db)` once (done by the app lifespan), then use
mark_needs_reset / mark_ready / get_readiness anywhere (e.g. a print-end watcher)."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

SCHEMA = """
CREATE TABLE IF NOT EXISTS printer_readiness (
  printer_id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'needs_reset',
  filament TEXT, nozzle TEXT, reason TEXT, confirmed_at TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS operator_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, printer_id TEXT NOT NULL, action TEXT NOT NULL, message TEXT,
  status TEXT NOT NULL DEFAULT 'open', created_at TEXT DEFAULT CURRENT_TIMESTAMP, resolved_at TEXT);
"""
ACTIONS = ("clear_bed", "change_filament", "change_nozzle", "other")

_db = None


def bind(db) -> None:
    global _db
    _db = db
    with db.lock:
        db.conn.executescript(SCHEMA)


def _d(db):
    d = db or _db
    if d is None:
        raise RuntimeError("readiness not bound to a database")
    return d


def get_readiness(printer_id: str, db=None) -> dict:
    """Unknown printers/rows are 'needs_reset' (conservative)."""
    r = _d(db).one("SELECT * FROM printer_readiness WHERE printer_id=?", (printer_id,))
    if not r:
        return {"printer_id": printer_id, "state": "needs_reset", "filament": None, "nozzle": None,
                "reason": "never confirmed", "confirmed_at": None}
    return {k: r[k] for k in ("printer_id", "state", "filament", "nozzle", "reason", "confirmed_at")}


def _upsert(db, pid, state, filament, nozzle, reason, confirmed):
    db.execute(
        "INSERT INTO printer_readiness(printer_id,state,filament,nozzle,reason,confirmed_at,updated_at) "
        "VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(printer_id) DO UPDATE SET state=excluded.state, "
        "filament=excluded.filament, nozzle=excluded.nozzle, reason=excluded.reason, "
        "confirmed_at=excluded.confirmed_at, updated_at=CURRENT_TIMESTAMP",
        (pid, state, filament, nozzle, reason, confirmed))


def mark_needs_reset(printer_id: str, reason: str = "", db=None) -> None:
    """Bed no longer clear (print started/ended). Keeps the last declared filament/nozzle."""
    d = _d(db)
    cur = get_readiness(printer_id, d)
    _upsert(d, printer_id, "needs_reset", cur["filament"], cur["nozzle"], reason, cur["confirmed_at"])


def mark_ready(printer_id: str, filament: str, nozzle: str, db=None) -> None:
    """A human declares: bed clear, `filament` and `nozzle` loaded."""
    d = _d(db)
    from datetime import datetime, timezone
    _upsert(d, printer_id, "ready", filament, nozzle, None, datetime.now(timezone.utc).isoformat(timespec="seconds"))


def check_start(printer_id: str, job_filament: str, job_nozzle: str, db=None) -> str | None:
    """None if a print of this job may start, else a message naming what is missing/mismatched."""
    r = get_readiness(printer_id, db)
    if r["state"] != "ready":
        return (f"printer {printer_id!r} is {r['state']} ({r['reason'] or 'no operator confirmation'}); a human must "
                f"clear the bed and mark it ready. Use request_operator_action(action='clear_bed').")
    problems = []
    if r["filament"] != job_filament:
        problems.append(f"filament: job needs {job_filament!r} but {r['filament']!r} is declared loaded "
                        f"(request_operator_action action='change_filament')")
    if r["nozzle"] != job_nozzle:
        problems.append(f"nozzle: job needs {job_nozzle!r} but {r['nozzle']!r} is declared loaded "
                        f"(request_operator_action action='change_nozzle')")
    return "; ".join(problems) or None


def create_request(printer_id: str, action: str, message: str, db=None) -> dict:
    d = _d(db)
    cur = d.execute("INSERT INTO operator_requests(printer_id,action,message) VALUES(?,?,?)",
                    (printer_id, action, message))
    return d.one("SELECT * FROM operator_requests WHERE id=?", (cur.lastrowid,))


# --- REST ------------------------------------------------------------------------------------
router = APIRouter(tags=["readiness"])


class ReadinessBody(BaseModel):
    state: str  # needs_reset | ready
    filament: str | None = None
    nozzle: str | None = None
    reason: str | None = None


def _known(request: Request, pid: str):
    if pid not in request.app.state.printers:
        raise HTTPException(404, "unknown printer")


@router.get("/api/printers/{pid}/readiness")
def read(pid: str, request: Request):
    _known(request, pid)
    return get_readiness(pid, request.app.state.db)


@router.put("/api/printers/{pid}/readiness")
def put(pid: str, body: ReadinessBody, request: Request):
    _known(request, pid)
    st = request.app.state
    if body.state == "needs_reset":
        mark_needs_reset(pid, body.reason or "set by operator", st.db)
    elif body.state == "ready":
        if not body.filament or not body.nozzle:
            raise HTTPException(422, "ready requires filament and nozzle")
        if body.filament not in st.profiles.listing()["filaments"]:
            raise HTTPException(422, f"unknown filament {body.filament!r}")
        if body.nozzle not in st.printers[pid].get("nozzles", []):
            raise HTTPException(422, f"nozzle {body.nozzle!r} not available on this printer")
        mark_ready(pid, body.filament, body.nozzle, st.db)
        st.db.execute("UPDATE operator_requests SET status='resolved', resolved_at=CURRENT_TIMESTAMP "
                      "WHERE printer_id=? AND status='open'", (pid,))
    else:
        raise HTTPException(422, "state must be needs_reset or ready")
    return get_readiness(pid, st.db)


@router.get("/api/operator-requests")
def operator_requests(request: Request, status: str | None = "open"):
    db = request.app.state.db
    if status:
        return db.all("SELECT * FROM operator_requests WHERE status=? ORDER BY id DESC", (status,))
    return db.all("SELECT * FROM operator_requests ORDER BY id DESC")


@router.post("/api/operator-requests/{rid}/resolve", status_code=204)
def resolve(rid: int, request: Request):
    request.app.state.db.execute(
        "UPDATE operator_requests SET status='resolved', resolved_at=CURRENT_TIMESTAMP WHERE id=?", (rid,))
