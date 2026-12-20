"""Printer MCP tools backed by OctoPrint: status (read) and start_print (confirm-gated).

Deliberately minimal: no motion, heater, raw G-code or file-management tools."""
from mcp.server.mcpserver.exceptions import ToolError

from ..octoprint import OctoPrintError
from .common import Deps, ann, control_for, require_confirm


def _summary(printer: dict, job: dict) -> dict:
    state = printer.get("state", {})
    temps = printer.get("temperature", {})
    temp_out = {k: {"actual": v.get("actual"), "target": v.get("target")} for k, v in temps.items()
                if isinstance(v, dict) and "actual" in v}
    prog = job.get("progress", {}) or {}
    jf = (job.get("job") or {}).get("file") or {}
    return {
        "state": state.get("text") or job.get("state"),
        "flags": state.get("flags", {}),
        "temperatures": temp_out,
        "current_job": {"file": jf.get("name"), "estimated_print_time_s": (job.get("job") or {}).get("estimatedPrintTime")},
        "progress": {"percent": prog.get("completion"), "print_time_s": prog.get("printTime"),
                     "time_left_s": prog.get("printTimeLeft")},
    }


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="Get printer status",
              annotations=ann("Get printer status", read_only=True, idempotent=True, open_world=True))
    async def get_printer_status(printer: str) -> dict:
        """Live state, temperatures (actual/target), current job file and print progress from OctoPrint."""
        c = control_for(deps.st, printer)
        try:
            p = await c.printer()
            j = await c.job()
        except OctoPrintError as e:
            raise ToolError(str(e))
        return {"printer": printer, **_summary(p, j)}

    @mcp.tool(title="Start print",
              annotations=ann("Start print", destructive=True, idempotent=False, open_world=True))
    async def start_print(printer: str, confirm: bool, file: str | None = None) -> dict:
        """START PRINTING on a physical printer (heats and moves). Requires confirm=true, which you may only
        set after the user has explicitly approved this print. Prints the file just sent with
        send_job_to_printer (the currently selected file), or `file` if given (selected first).
        Fails unless the printer is operational and idle."""
        require_confirm(confirm, "start_print")
        c = control_for(deps.st, printer)
        try:
            p = await c.printer()
            flags = p.get("state", {}).get("flags", {})
            if not flags.get("operational"):
                raise ToolError("printer is not operational")
            if flags.get("printing") or flags.get("paused"):
                raise ToolError("printer is already printing or paused")
            if file:
                await c.select_file(file)
            j = await c.job()
            name = ((j.get("job") or {}).get("file") or {}).get("name")
            if not name:
                raise ToolError("no file selected; call send_job_to_printer first or pass file=")
            await c.start_job()
        except OctoPrintError as e:
            raise ToolError(str(e))
        return {"printer": printer, "started": True, "file": name}
