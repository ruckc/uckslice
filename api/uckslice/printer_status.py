"""GET /api/printers/{id}/status: live printer state from uckprint for the operator UI.

Always answers 200 for a known printer; `available=false` plus a `message` explains why live data is missing
(uckprint not configured or unreachable) so the UI can degrade gracefully. `connection` is uckprint's: `released`
means the serial port was handed to another program (e.g. OctoPrint) and uckprint can't print on it."""
from fastapi import APIRouter, HTTPException, Request

from .uckprint import UckprintError, status_view, unavailable

router = APIRouter(tags=["printers"])


@router.get("/api/printers/{pid}/status")
def printer_status(pid: str, request: Request):  # sync: runs in the threadpool, the client is blocking
    st = request.app.state
    if pid not in st.printers:
        raise HTTPException(404, "unknown printer")
    try:
        return status_view(pid, st.uckprint.printer(pid, timeout=5))
    except UckprintError as e:
        return unavailable(pid, e)
