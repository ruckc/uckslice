"""Printer MCP tools backed by OctoPrint: status (read) and start_print (confirm-gated).

Deliberately minimal: no motion, heater, raw G-code or file-management tools."""
from mcp.server.mcpserver.exceptions import ToolError

from pathlib import Path
from typing import Literal

from .. import notify, readiness
from ..auth import identity
from ..auth.mcp_scopes import current_principal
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
        return {"printer": printer, **_summary(p, j), "readiness": readiness.get_readiness(printer, deps.st.db)}

    @mcp.tool(title="Start print",
              annotations=ann("Start print", destructive=True, idempotent=False, open_world=True))
    async def start_print(printer: str, job_id: int, confirm: bool) -> dict:
        """START PRINTING a sliced job (already sent with send_job_to_printer) on a physical printer.
        Requires confirm=true, which you may only set after the user approved this print. Refused unless a human
        has marked the printer `ready` (bed clear) AND the declared loaded filament and nozzle equal the job's;
        there is no override. On success the printer becomes needs_reset. If refused, call
        request_operator_action to ask a human to fix it."""
        require_confirm(confirm, "start_print")
        st = deps.st
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not j:
            raise ToolError(f"no such job {job_id}")
        if j["status"] != "done":
            raise ToolError(f"job is {j['status']}, not done")
        if j["printer"] != printer:
            raise ToolError(f"job was sliced for {j['printer']!r}, not {printer!r}")
        bad = readiness.check_start(printer, j["filament"], j["nozzle"], st.db)
        if bad:
            raise ToolError("Refused: " + bad)
        fname = Path(j["model_name"]).stem + ".gcode"
        c = control_for(st, printer)
        try:
            p = await c.printer()
            flags = p.get("state", {}).get("flags", {})
            if not flags.get("operational"):
                raise ToolError("printer is not operational")
            if flags.get("printing") or flags.get("paused"):
                raise ToolError("printer is already printing or paused")
            await c.select_file(fname)
            await c.start_job()
        except OctoPrintError as e:
            raise ToolError(str(e))
        readiness.mark_needs_reset(printer, f"print of job {job_id} started", st.db)
        return {"printer": printer, "job_id": job_id, "started": True, "file": fname}

    @mcp.tool(title="Request operator action",
              annotations=ann("Request operator action", destructive=False, idempotent=False, open_world=True))
    def request_operator_action(printer: str, action: Literal["clear_bed", "change_filament", "change_nozzle", "other"],
                                message: str) -> dict:
        """Ask a human to do something physical (clear the bed, change filament/nozzle). Records an open request
        (shown in the UI) and sends a notification. Does not change printer state."""
        st = deps.st
        if printer not in st.printers:
            raise ToolError(f"unknown printer {printer!r}; known: {sorted(st.printers)}")
        req = readiness.create_request(printer, action, message, st.db)
        who, email = current_principal()
        identity.record_operator_requester(st.db, req['id'], who, email)
        name = st.printers[printer]["name"]
        notify.notify("operator_action_requested", {"title": f"{name}: {action.replace('_', ' ')}",
                                                    "body": message, "url": "/", "tag": f"operator-{req['id']}"})
        return req
