"""Shared helpers for MCP tool modules."""
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from ..octoprint_control import OctoPrintControl


class Deps:
    """Late-bound access to the FastAPI app state (db, box, printers... exist only after lifespan start)."""

    def __init__(self, app):
        self.app = app

    @property
    def st(self):
        return self.app.state


def ann(title: str, *, read_only=False, destructive=False, idempotent=False, open_world=False) -> ToolAnnotations:
    """Always sets every hint explicitly so clients never fall back on spec defaults."""
    return ToolAnnotations(title=title, read_only_hint=read_only,
                           destructive_hint=False if read_only else destructive,
                           idempotent_hint=idempotent, open_world_hint=open_world)


def require_confirm(confirm: bool, what: str) -> None:
    if confirm is not True:
        raise ToolError(f"Refused: {what} acts on a physical printer. Describe the action to the user, get their "
                        f"explicit approval, then call again with confirm=true.")


def printer_conn(st, pid: str) -> tuple[str, str]:
    if pid not in st.printers:
        raise ToolError(f"unknown printer {pid!r}; known: {sorted(st.printers)}")
    cfg = st.db.one("SELECT * FROM printer_cfg WHERE id=?", (pid,)) or {}
    url = cfg.get("octoprint_url") or st.printers[pid].get("octoprint_url")
    if not cfg.get("api_key_enc") or not url:
        raise ToolError(f"printer {pid!r} has no OctoPrint URL/API key configured")
    return url, st.box.decrypt(cfg["api_key_enc"])


def control_for(st, pid: str) -> OctoPrintControl:
    url, key = printer_conn(st, pid)
    return OctoPrintControl(url, key)
