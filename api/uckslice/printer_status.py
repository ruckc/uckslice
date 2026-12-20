"""GET /api/printers/{id}/status: live OctoPrint state for the operator UI.

Always answers 200 for a known printer; `available=false` plus a `message` explains why live data is
missing (no API key / OctoPrint unreachable) so the UI can degrade gracefully."""
from fastapi import APIRouter, HTTPException, Request

from .mcp.control import _summary
from .octoprint import OctoPrintError
from .octoprint_control import OctoPrintControl

router = APIRouter(tags=["printers"])


@router.get("/api/printers/{pid}/status")
async def printer_status(pid: str, request: Request):
    st = request.app.state
    if pid not in st.printers:
        raise HTTPException(404, "unknown printer")
    cfg = st.db.one("SELECT * FROM printer_cfg WHERE id=?", (pid,)) or {}
    url = cfg.get("octoprint_url") or st.printers[pid].get("octoprint_url")
    if not cfg.get("api_key_enc"):
        return {"printer": pid, "available": False, "reason": "no_api_key",
                "message": "No OctoPrint API key is configured for this printer, so live status is unavailable."}
    if not url:
        return {"printer": pid, "available": False, "reason": "no_url",
                "message": "No OctoPrint URL is configured for this printer."}
    c = OctoPrintControl(url, st.box.decrypt(cfg["api_key_enc"]), timeout=5)
    try:
        p = await c.printer()
        j = await c.job()
    except OctoPrintError as e:
        return {"printer": pid, "available": False, "reason": "unreachable",
                "message": f"OctoPrint is unreachable or returned an error: {e}"}
    return {"printer": pid, "available": True, **_summary(p, j)}
