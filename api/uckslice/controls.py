"""Printer controls (the printer page's panel): temperatures, homing, jogging, extruding, fan, motors off, emergency
stop, firmware restart, queue pause and a G-code console, all relayed to uckprint (`POST /printers/{id}/actions`,
`/gcode`, `/queue/pause|resume`). uckprint answers 202 when a command is queued to the printer; what the firmware says
back ("!! Must home axis first", "echo:cold extrusion prevented") arrives as `printer.console` events, which the event
watcher keeps per printer and `GET .../console` returns. Temperature targets are capped by the printer's profile
(`_limits`): the nozzle stays NOZZLE_MARGIN_C under the firmware max_temp, the bed at its limit."""
import json
import time
from typing import Annotated, Literal, Union

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import identity
from .uckprint import UckprintError

router = APIRouter(tags=["printers"])
NOZZLE_MARGIN_C = 15  # as profiles/validate.py
EXTRUDE_MIN_C = 170   # Klipper min_extrude_temp on the Ender 5; uckprint refuses colder extrusion anyway
# Unload filament: a short push to form a clean tip, then one fast pull out of the hotend. A fast pull clears the
# melt zone in one go; slow long retracts are what jam an all-metal hotend, so plain Retract is capped instead.
UNLOAD = [{"action": "extrude", "length_mm": 10, "speed_mm_s": 5},
          {"action": "extrude", "length_mm": -80, "speed_mm_s": 40}]


class Home(BaseModel):
    action: Literal["home"]
    axes: list[Literal["x", "y", "z"]] = []


class SetTemp(BaseModel):
    action: Literal["set_temperature"]
    heater: Literal["tool0", "bed"]
    target: float = Field(ge=0, le=300)


class Simple(BaseModel):
    action: Literal["cooldown", "emergency_stop", "connect", "motors_off", "unload"]


class Move(BaseModel):
    action: Literal["move"]
    x: float = Field(0, ge=-500, le=500)
    y: float = Field(0, ge=-500, le=500)
    z: float = Field(0, ge=-500, le=500)
    speed_mm_s: float | None = Field(None, gt=0, le=300)


class Extrude(BaseModel):
    action: Literal["extrude"]
    length_mm: float = Field(ge=-200, le=200)
    speed_mm_s: float = Field(5, ge=0.1, le=50)


class Fan(BaseModel):
    action: Literal["fan"]
    speed: float = Field(ge=0, le=1)


class Light(BaseModel):
    """The camera light (a WS2812B strip on the Ender 5); allowed while printing."""
    action: Literal["light"]
    on: bool
    brightness: float = Field(1, ge=0, le=1)
    color: str = Field("#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")


class SetWorkOrigin(BaseModel):
    """CNC: make the tool's current position the work origin on these axes (uckprint sends G92; refused while a job
    runs or is paused). Touch off Z after a bit change; X/Y stay put between the files of one part."""
    action: Literal["set_work_origin"]
    axes: list[Literal["x", "y", "z"]] = Field(default_factory=lambda: ["z"], min_length=1)


Control = Annotated[Union[Home, SetTemp, Simple, Move, Extrude, Fan, Light, SetWorkOrigin],
                    Field(discriminator="action")]


class Gcode(BaseModel):
    lines: list[str] = Field(min_length=1, max_length=100)
    while_printing: bool = False


def limits(st, pid: str) -> dict:
    """{nozzle_max_c, bed_max_c, retract_max_mm} for controls, from the printer's profile `_limits`."""
    try:
        lim = json.loads((st.s.profiles_dir / "printers" / pid / "machine.json").read_text()).get("_limits") or {}
    except (OSError, ValueError):
        lim = {}
    noz = lim.get("nozzle_max_c")
    return {"nozzle_max_c": (noz - NOZZLE_MARGIN_C) if noz else 250, "bed_max_c": lim.get("bed_max_c") or 100,
            "retract_max_mm": lim.get("retract_max_mm") or 1.5}


def _known(st, pid: str):
    if pid not in st.printers:
        raise HTTPException(404, "unknown printer")


def _relay(fn):
    try:
        return fn()
    except UckprintError as e:
        raise HTTPException(e.status if 400 <= e.status < 500 else 502, e.message)


@router.get("/api/printers/{pid}/controls")
def control_info(pid: str, request: Request):
    """Caps and temperature presets (one per filament, from its profile on this printer's first nozzle)."""
    st = request.app.state
    _known(st, pid)
    presets = []
    nozzles = st.printers[pid].get("nozzles") or ["0.4"]
    for fil in st.profiles.listing().get("filaments") or []:
        try:
            r = st.profiles.resolve(pid, str(nozzles[0]), fil)
        except Exception:
            continue
        f = r.filament
        first = lambda k: (f.get(k) or [None])[0]  # noqa: E731
        try:
            presets.append({"filament": fil, "nozzle": float(first("nozzle_temperature")),
                            "bed": float(first("hot_plate_temp") or first("textured_plate_temp") or 0)})
        except (TypeError, ValueError):
            continue
    return {**limits(st, pid), "extrude_min_c": EXTRUDE_MIN_C, "presets": presets}


@router.post("/api/printers/{pid}/control", status_code=202)
def control(pid: str, body: Control, request: Request):
    st = request.app.state
    _known(st, pid)
    if isinstance(body, SetTemp):
        cap = limits(st, pid)["nozzle_max_c" if body.heater == "tool0" else "bed_max_c"]
        if body.target > cap:
            raise HTTPException(422, f"{body.target:g} °C is above this printer's limit of {cap:g} °C")
    if isinstance(body, Move) and not (body.x or body.y or body.z):
        raise HTTPException(422, "move at least one axis")
    if isinstance(body, Extrude) and -body.length_mm > (cap := limits(st, pid)["retract_max_mm"]):
        raise HTTPException(422, f"retract at most {cap:g} mm on this hotend; use Unload filament to take it out")
    actor = identity.user_label(identity.request_user(request))
    at = time.time()
    steps = UNLOAD if body.action == "unload" else [body.model_dump(exclude_none=True)]
    for step in steps:
        _relay(lambda: st.uckprint.printer_action(pid, step, actor=actor))
    return {"accepted": True, "at": at}


@router.post("/api/printers/{pid}/gcode", status_code=202)
def gcode(pid: str, body: Gcode, request: Request):
    st = request.app.state
    _known(st, pid)
    lines = [ln.strip() for ln in body.lines if ln.strip()]
    if not lines:
        raise HTTPException(422, "no G-code to send")
    at = time.time()
    _relay(lambda: st.uckprint.send_gcode(pid, {"lines": lines, "while_printing": body.while_printing},
                                          actor=identity.user_label(identity.request_user(request))))
    return {"accepted": True, "at": at}


@router.get("/api/printers/{pid}/console")
def console(pid: str, request: Request, since: float = 0):
    """Printer replies (printer.console events) after `since` (epoch seconds), oldest first."""
    st = request.app.state
    _known(st, pid)
    w = getattr(st, "watcher", None)
    return {"lines": w.console_since(pid, since) if w else [], "now": time.time()}


@router.post("/api/printers/{pid}/queue/{op}", status_code=202)
def queue_pause(pid: str, op: Literal["pause", "resume"], request: Request):
    st = request.app.state
    _known(st, pid)
    _relay(lambda: st.uckprint.queue_op(pid, op, actor=identity.user_label(identity.request_user(request))))
    return {"queue": "paused" if op == "pause" else "running"}
