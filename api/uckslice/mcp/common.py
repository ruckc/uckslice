"""Shared helpers for MCP tool modules."""
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations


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


def known_printer(st, pid: str) -> None:
    if pid not in st.printers:
        raise ToolError(f"unknown printer {pid!r}; known: {sorted(st.printers)}")
