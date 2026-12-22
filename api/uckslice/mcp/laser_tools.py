"""MCP tools for laser jobs (see docs/laser.md)."""
from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from .. import laser_api
from ..auth.mcp_scopes import current_principal
from .common import Deps, ann


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="List laser presets", annotations=ann("List laser material presets", read_only=True,
                                                            idempotent=True))
    def list_laser_presets() -> dict:
        """Laser material presets for the Snapmaker laser modules (laser_w 10 or 1.6): mode (vector for SVG cut or
        line engrave, raster for PNG/JPEG engrave), power %, speed mm/min, passes, line interval. status 'unverified':
        starting points, not yet burned on this machine."""
        return laser_api.presets(deps.st.s.profiles_dir)

    @mcp.tool(title="Create laser job", annotations=ann("Make laser G-code from a design", destructive=False,
                                                          idempotent=False))
    def create_laser_job(model_id: int, printer: str, preset: str | None = None, power_pct: float | None = None,
                         speed: float | None = None, passes: int | None = None, anchor: str = "center",
                         rot_z: float = 0, scale: float = 1, width_mm: float | None = None,
                         line_interval: float | None = None, levels: int | None = None) -> dict:
        """Make laser G-code from a catalog design (SVG: vector; PNG/JPEG: raster) for a printer with a laser
        toolhead, kept as a G-code version of the design. Coordinates are relative to the work origin set at the
        machine; anchor 'center' or 'bottom-left' says which point of the design sits on it. preset (from
        list_laser_presets) sets power/speed/passes; the other arguments override it. Does not touch any printer:
        send it with send_job_to_printer (uckprint holds it until it is released at the machine)."""
        try:
            body = laser_api.LaserBody(model_id=model_id, printer=printer, preset=preset, power_pct=power_pct,
                                       speed=speed, passes=passes, anchor=anchor, rot_z=rot_z, scale=scale,
                                       width_mm=width_mm, line_interval=line_interval, levels=levels)
            jid = laser_api.create_job(deps.st, body, current_principal()[0])
        except ValidationError as e:
            raise ToolError(str(e))
        except HTTPException as e:
            raise ToolError(e.detail if isinstance(e.detail, str) else str(e.detail))
        return deps.st.job_view(deps.st, jid)
