"""MCP tools for calibration benchmarks (see docs/calibration.md)."""
from types import SimpleNamespace

from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError

from .. import benchmarks, calibration
from ..auth.mcp_scopes import current_principal
from .common import Deps, ann


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="List benchmarks", annotations=ann("List calibration benchmarks", read_only=True, idempotent=True))
    def list_benchmarks(printer: str, nozzle: str, filament: str) -> list[dict]:
        """The calibration benchmarks (first layer, temperature tower, flow, pressure advance, retraction, cube, fit
        tolerance): what each tests, how to read the print, its parameters and the defaults for this printer, nozzle
        and filament."""
        st = deps.st
        if printer not in st.printers:
            raise ToolError(f"unknown printer {printer!r}; known: {sorted(st.printers)}")
        return [b.info({**st.printers[printer], "id": printer}, nozzle, filament) for b in benchmarks.BENCHMARKS.values()]

    @mcp.tool(title="Run benchmark",
              annotations=ann("Slice a calibration benchmark", destructive=False, idempotent=False))
    def run_benchmark(benchmark: str, printer: str, nozzle: str, filament: str,
                      params: dict[str, float] | None = None, rot_z: float = 0, x: float | None = None,
                      y: float | None = None) -> dict:
        """Generate a benchmark model (kept in the catalog's Calibration folder) and queue its slice with the sweep
        applied (e.g. a temperature per tower block). params overrides the defaults from list_benchmarks (start, end,
        step). The model is centered on the bed unless x/y (bed mm, the footprint's center) are given;
        rot_z turns it about Z in degrees. Returns the job, whose benchmark.sections say which part of the print got
        which value. Does not touch any printer: send it with send_job_to_printer like any job."""
        req = SimpleNamespace(app=SimpleNamespace(state=deps.st))
        try:
            jid = calibration.start_run(req, benchmark, printer, nozzle, filament, params, current_principal()[0],
                                         {"x": x, "y": y, "rot_z": rot_z})
        except HTTPException as e:
            raise ToolError(e.detail if isinstance(e.detail, str) else str(e.detail))
        return deps.st.job_view(deps.st, jid)

    @mcp.tool(title="Calibration results",
              annotations=ann("What the benchmarks found", read_only=True, idempotent=True))
    def calibration_results() -> list[dict]:
        """Per printer, nozzle, filament and benchmark: the number of prints, the latest one, and the latest result
        (the picked best section, e.g. 215 °C, or a verdict). Picks are recorded with record_print_result."""
        return calibration.results(deps.st.db)
