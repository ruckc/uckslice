"""Printer readiness (held by uckprint) and operator requests (held here).

A model drives prints; humans clear the bed and change filament/nozzle, then declare it. The declaration lives in
uckprint, which refuses to start a job unless the printer is `ready` with the job's filament and nozzle, and flips
the printer back to `needs_reset` when a print ends. uckslice proxies it for its UI and MCP tools and keeps the
operator requests (what the model asked a human to do), which uckprint knows nothing about.

Import-safe: call `bind(db)` once (done by the app lifespan), then create_request anywhere."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import identity
from .uckprint import Uckprint, UckprintError

ACTIONS = ("clear_bed", "change_filament", "change_nozzle", "other")

_db = None


def bind(db) -> None:
    global _db
    _db = db


def _d(db):
    d = db or _db
    if d is None:
        raise RuntimeError("readiness not bound to a database")
    return d


def get_readiness(printer_id: str, up: Uckprint) -> dict:
    """uckprint's readiness, or a conservative needs_reset with the reason when uckprint can't be asked."""
    try:
        r = up.readiness(printer_id)
    except UckprintError as e:
        return {"printer_id": printer_id, "state": "needs_reset", "filament": None, "nozzle": None,
                "reason": e.message, "confirmed_at": None, "confirmed_by": None, "available": False}
    return {"printer_id": printer_id, "state": r.get("state", "needs_reset"), "filament": r.get("filament"),
            "nozzle": r.get("nozzle"), "reason": r.get("reason"), "confirmed_at": r.get("confirmed_at"),
            "confirmed_by": r.get("confirmed_by"), "available": True}


def create_request(printer_id: str, action: str, message: str, db=None) -> dict:
    d = _d(db)
    rid = d.insert("INSERT INTO operator_requests(printer_id,action,message) VALUES(?,?,?) RETURNING id",
                   (printer_id, action, message))
    return d.one("SELECT * FROM operator_requests WHERE id=?", (rid,))


def resolve_open(printer_id: str, db=None) -> None:
    _d(db).execute("UPDATE operator_requests SET status='resolved', resolved_at=CURRENT_TIMESTAMP "
                   "WHERE printer_id=? AND status='open'", (printer_id,))


# --- REST ------------------------------------------------------------------------------------
router = APIRouter(tags=["readiness"])


class Bit(BaseModel):
    type: Literal["flat", "ball", "v"]
    diameter_mm: float = Field(gt=0, le=25)


class ReadinessBody(BaseModel):
    state: str  # needs_reset | ready
    tool: Literal["fdm", "laser", "cnc"] = "fdm"
    filament: str | None = None  # fdm
    nozzle: str | None = None  # fdm
    bit: Bit | None = None  # cnc: the bit fitted; a job made for another one won't start
    reason: str | None = None


def _known(request: Request, pid: str):
    if pid not in request.app.state.printers:
        raise HTTPException(404, "unknown printer")


def _upstream(e: UckprintError) -> HTTPException:
    # uckprint's own 4xx (validation, unknown printer) pass through; anything else is a bad gateway
    return HTTPException(e.status if 400 <= e.status < 500 else 502, e.message)


@router.get("/api/printers/{pid}/readiness")
def read(pid: str, request: Request):
    _known(request, pid)
    return get_readiness(pid, request.app.state.uckprint)


@router.put("/api/printers/{pid}/readiness")
def put(pid: str, body: ReadinessBody, request: Request):
    _known(request, pid)
    st = request.app.state
    if body.state == "needs_reset":
        upd = {"state": "needs_reset", "reason": body.reason or "set by operator"}
    elif body.state == "ready" and body.tool != "fdm":
        if body.tool not in (st.printers[pid].get("tools") or ["fdm"]):
            raise HTTPException(422, f"{st.printers[pid]['name']} has no {body.tool} toolhead")
        upd = {"state": "ready", "tool": body.tool}
        if body.tool == "cnc":
            if body.bit is None:
                raise HTTPException(422, "ready with the CNC toolhead requires the bit (type and diameter)")
            upd["bit"] = body.bit.model_dump()
    elif body.state == "ready":
        if not body.filament or not body.nozzle:
            raise HTTPException(422, "ready requires filament and nozzle")
        if body.filament not in st.profiles.listing()["filaments"]:
            raise HTTPException(422, f"unknown filament {body.filament!r}")
        if body.nozzle not in st.printers[pid].get("nozzles", []):
            raise HTTPException(422, f"nozzle {body.nozzle!r} not available on this printer")
        upd = {"state": "ready", "filament": body.filament, "nozzle": body.nozzle}
    else:
        raise HTTPException(422, "state must be needs_reset or ready")
    try:
        st.uckprint.set_readiness(pid, upd, actor=identity.user_label(identity.request_user(request)))
    except UckprintError as e:
        raise _upstream(e)
    if body.state == "ready":
        resolve_open(pid, st.db)
    return get_readiness(pid, st.uckprint)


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
