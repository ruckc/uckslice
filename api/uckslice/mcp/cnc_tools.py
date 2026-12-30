"""MCP tools for CNC jobs (see docs/cnc.md): finished CNC G-code from the catalog, checked, sent held."""
from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from .. import cnc_api
from ..auth.mcp_scopes import current_principal
from .common import Deps, ann


def _detail(e: HTTPException) -> str:
    d = e.detail
    if isinstance(d, dict):
        return f"{d.get('message', 'refused')}: " + "; ".join(d.get("errors") or [])
    return d if isinstance(d, str) else str(d)


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="Check CNC file", annotations=ann("Check a CNC toolpath without saving", read_only=True,
                                                       idempotent=True))
    def check_cnc_file(model_id: int, printer: str, stock_mm: dict | None = None,
                       origin: str = "stock-top-center") -> dict:
        """Check a catalog CNC file (.cnc/.nc, uploaded with upload_model) against the printer's CNC work area and the
        rules uckprint enforces, without saving anything. Returns {ok, errors, warnings, bounds_mm, size_mm, cut_mm,
        rapid_mm, estimated_s}. stock_mm {x, y, z}; origin 'stock-top-center' or 'stock-top-front-left' (Z0 is the
        stock top)."""
        try:
            body = cnc_api.PreviewBody(model_id=model_id, printer=printer, stock_mm=stock_mm, origin=origin)
            _, _, res = cnc_api.analyze(deps.st, body)
        except ValidationError as e:
            raise ToolError(str(e))
        except HTTPException as e:
            raise ToolError(_detail(e))
        return res.view()

    @mcp.tool(title="Create CNC job", annotations=ann("Keep a checked CNC toolpath as a job", destructive=False,
                                                       idempotent=False))
    def create_cnc_job(model_id: int, printer: str, bit: dict, spindle_rpm: float, stock_mm: dict, material: str,
                       origin: str = "stock-top-center", estimated_time_s: int | None = None,
                       sequence: dict | None = None) -> dict:
        """Keep a catalog CNC file (.cnc/.nc: a finished toolpath, not sliced) as a CNC job for a printer with a CNC
        toolhead, after checking it. bit {type: flat|ball|v, diameter_mm, flutes?, angle_deg? (v)}: the person must
        declare the same bit before it starts. stock_mm {x, y, z}: feed moves must stay on it and nothing below -z.
        origin: 'stock-top-center' or 'stock-top-front-left' (Z0 = stock top, zeroed on the machine). sequence
        {group, index (0-based), count, label?} for multi-file parts (roughing, finishing, underside): uckprint runs
        them in order. G-code rules: lift to a safe Z first; M3 P<percent> then G4 dwell before cutting; M5 at the
        end; no G28/G53; XY rapids at least 1 mm above the stock. Refused (with the list of errors) otherwise. Does
        not touch any printer: send it with send_job_to_printer (uckprint holds it until it is released at the
        machine)."""
        try:
            body = cnc_api.CncBody(model_id=model_id, printer=printer, bit=bit, spindle_rpm=spindle_rpm,
                                   stock_mm=stock_mm, material=material, origin=origin,
                                   estimated_time_s=estimated_time_s, sequence=sequence)
            jid, analysis = cnc_api.create_job(deps.st, body, current_principal()[0])
        except ValidationError as e:
            raise ToolError(str(e))
        except HTTPException as e:
            raise ToolError(_detail(e))
        return {**deps.st.job_view(deps.st, jid), "analysis": analysis}
