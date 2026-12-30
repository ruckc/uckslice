"""MCP tools for overprinting (see docs/overprint.md): colour after colour onto the part still on the bed."""
from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from .. import overprint_api
from ..auth.mcp_scopes import current_principal
from .common import Deps, ann
from .cnc_tools import _detail


def _body(model_id, printer, nozzle, colours, duct, allow_partial, graze_mm) -> overprint_api.OverprintBody:
    return overprint_api.OverprintBody(model_id=model_id, printer=printer, nozzle=nozzle, colours=colours,
                                       toolhead={"duct": duct}, allow_partial=allow_partial, graze_mm=graze_mm)


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="Check overprint", annotations=ann("Check a colour-by-colour overprint plan without saving",
                                                        read_only=True, idempotent=True))
    def check_overprint(model_id: int, printer: str, nozzle: str, colours: list[dict], duct: bool = True,
                        allow_partial: bool = False, graze_mm: float = overprint_api.GRAZE_MM) -> dict:
        """Check whether a multi-part 3MF (one object with parts such as land, water, roads, buildings at their true
        positions: terrainprint's overprint export, uploaded with upload_model) can be printed colour after colour
        onto the part still on the bed, without the toolhead hitting what is already printed. colours: [{part,
        filament}] in print order, base first (filament ids from list_profiles; the parts are listed by get_model's
        file, in the file's extruder order). duct: the Ender 5's part-cooling duct stays on (off reaches more).
        allow_partial: show which failing pieces would be left out. graze_mm (default 0.5, 0 = strict): the nozzle
        may touch printed plastic by this much at an edge (a graze, not a collision). Returns {ok, printable, toolhead, phases: [{part,
        filament, ok, min_clearance_mm, pieces, failing_pieces, grazing_pieces, regions: [{part, piece, x_min, y_min, x_max, y_max,
        worst_mm, solid}]}], dropped, skipped_parts}. Nothing is sliced or saved."""
        try:
            body = _body(model_id, printer, nozzle, colours, duct, allow_partial, graze_mm)
            res = overprint_api.check(deps.st, body, picture=False)
        except ValidationError as e:
            raise ToolError(str(e))
        except HTTPException as e:
            raise ToolError(_detail(e))
        return overprint_api.public(res)

    @mcp.tool(title="Create overprint job", annotations=ann("Queue a colour-by-colour overprint slice",
                                                             destructive=False, idempotent=False))
    def create_overprint_job(model_id: int, printer: str, nozzle: str, colours: list[dict], duct: bool = True,
                             allow_partial: bool = False, graze_mm: float = overprint_api.GRAZE_MM) -> dict:
        """Check an overprint plan (see check_overprint) and queue its slice as one job: every part sliced together,
        then printed colour after colour (print order = colours, base first) with a pause for the filament swap
        between colours (FILAMENT_SWAP COLOR=<part>-<filament>: uckprint pauses for it). Refused with the colliding
        regions when the toolhead would hit the part, unless allow_partial: then the failing pieces are left out (print them
        separately and glue them in place). The G-code is checked again after slicing; poll get_job until done. The
        job's filament is the first colour's; the colour plan is in job.overprint. Does not touch any printer: send
        it with send_job_to_printer."""
        try:
            jid, res = overprint_api.create_job(deps.st, _body(model_id, printer, nozzle, colours, duct,
                                                               allow_partial, graze_mm), current_principal()[0])
        except ValidationError as e:
            raise ToolError(str(e))
        except HTTPException as e:
            raise ToolError(_detail(e))
        return {**deps.st.job_view(deps.st, jid), "check": res}
