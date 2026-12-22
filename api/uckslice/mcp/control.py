"""Printer MCP tools backed by uckprint: status (read), start_print (confirm-gated) and operator requests.

Deliberately minimal: no motion, heater, raw G-code or file-management tools. uckprint enforces the start gate
(printer ready, declared filament and nozzle equal the job's); start_print asks it with require_ready=true."""
from typing import Literal

import asyncio

from mcp.server.mcpserver.exceptions import ToolError

from .. import notify, readiness
from ..auth import identity
from ..auth.mcp_scopes import current_principal
from ..uckprint import UckprintError, status_view
from .common import Deps, ann, known_printer, require_confirm

HINTS = {
    "needs_reset": "a human must clear the bed and mark it ready: request_operator_action(action='clear_bed')",
    "filament_mismatch": "the loaded filament differs: request_operator_action(action='change_filament')",
    "nozzle_mismatch": "the fitted nozzle differs: request_operator_action(action='change_nozzle')",
    "printer_busy": "the printer is busy with another job",
    "printer_offline": "uckprint is not connected to the printer (or it is released to another program)",
}


def _refused(e: UckprintError) -> ToolError:
    hint = HINTS.get(e.blocked_reason or "") or HINTS.get(e.code or "")
    return ToolError(f"Refused: {e.message}" + (f"; {hint}" if hint else ""))


def register(mcp, deps: Deps) -> None:
    @mcp.tool(title="Get printer status",
              annotations=ann("Get printer status", read_only=True, idempotent=True, open_world=True))
    async def get_printer_status(printer: str) -> dict:
        """Live connection and state, temperatures (actual/target), current job, progress and queue from uckprint,
        plus readiness. connection=released means the printer is handed to another program and can't print here."""
        st = deps.st
        known_printer(st, printer)
        try:
            p = await asyncio.to_thread(lambda: st.uckprint.printer(printer, timeout=10))
        except UckprintError as e:
            raise ToolError(e.message)
        r = await asyncio.to_thread(readiness.get_readiness, printer, st.uckprint)
        return {**status_view(printer, p), "readiness": r}

    @mcp.tool(title="Start print",
              annotations=ann("Start print", destructive=True, idempotent=False, open_world=True))
    async def start_print(printer: str, job_id: int, confirm: bool) -> dict:
        """START PRINTING a sliced job (already sent with send_job_to_printer) on a physical printer.
        Requires confirm=true, which you may only set after the user approved this print. uckprint refuses it unless
        a human has marked the printer `ready` (bed clear) AND the declared loaded filament and nozzle equal the
        job's; there is no override. When the print ends the printer becomes needs_reset. If refused, call
        request_operator_action to ask a human to fix it."""
        require_confirm(confirm, "start_print")
        st = deps.st
        known_printer(st, printer)
        j = st.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not j:
            raise ToolError(f"no such job {job_id}")
        if j["send_status"] != "sent" or not j["uckprint_job_id"]:
            raise ToolError(f"job {job_id} is not on a printer yet; call send_job_to_printer first")
        sent_to = j["send_printer"] or j["printer"]
        if sent_to != printer:
            raise ToolError(f"job {job_id} was sent to {sent_to!r}, not {printer!r}")
        actor = current_principal()[0]  # read in the request context, not the worker thread
        try:
            out = await asyncio.to_thread(lambda: st.uckprint.patch_job(
                j["uckprint_job_id"], {"hold": False, "require_ready": True}, actor=actor))
        except UckprintError as e:
            if e.status == 404:
                raise ToolError(f"uckprint no longer has job {j['uckprint_job_id']}; send it again")
            raise _refused(e)
        return {"printer": printer, "job_id": job_id, "uckprint_job_id": out.get("id"), "started": True,
                "state": out.get("state"), "position": out.get("position")}

    @mcp.tool(title="Request operator action",
              annotations=ann("Request operator action", destructive=False, idempotent=False, open_world=True))
    def request_operator_action(printer: str, action: Literal["clear_bed", "change_filament", "change_nozzle", "other"],
                                message: str) -> dict:
        """Ask a human to do something physical (clear the bed, change filament/nozzle). Records an open request
        (shown in the UI) and sends a notification. Does not change printer state."""
        st = deps.st
        known_printer(st, printer)
        req = readiness.create_request(printer, action, message, st.db)
        who, email = current_principal()
        identity.record_operator_requester(st.db, req['id'], who, email)
        name = st.printers[printer]["name"]
        notify.notify("operator_action_requested", {"title": f"{name}: {action.replace('_', ' ')}",
                                                    "body": message, "url": "/printers", "tag": f"operator-{req['id']}"})
        return req
