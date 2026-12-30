"""Per-tool OAuth scope enforcement and caller attribution for MCP tools."""
import functools
import inspect

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError

from .config import SCOPE_PRINT, SCOPE_READ, SCOPE_SLICE

TOOL_SCOPES = {
    "list_printers": SCOPE_READ, "list_profiles": SCOPE_READ, "get_job": SCOPE_READ, "list_jobs": SCOPE_READ,
    "get_gcode_preview": SCOPE_READ, "get_printer_status": SCOPE_READ,
    "list_models": SCOPE_READ, "get_model": SCOPE_READ, "organize_model": SCOPE_SLICE, "record_print_result": SCOPE_SLICE,
    "list_benchmarks": SCOPE_READ, "calibration_results": SCOPE_READ, "run_benchmark": SCOPE_SLICE,
    "list_laser_presets": SCOPE_READ, "create_laser_job": SCOPE_SLICE,
    "check_cnc_file": SCOPE_READ, "create_cnc_job": SCOPE_SLICE,
    "check_overprint": SCOPE_READ, "create_overprint_job": SCOPE_SLICE,
    "upload_model": SCOPE_SLICE, "submit_slice_job": SCOPE_SLICE, "send_job_to_printer": SCOPE_SLICE,
    "start_print": SCOPE_PRINT, "request_operator_action": SCOPE_PRINT,
}


def current_principal() -> tuple[str | None, str | None]:
    """(principal label, email) of the MCP caller: static token, OAuth user, or None."""
    t = get_access_token()
    if not t:
        return None, None
    email = (t.claims or {}).get("email")
    return (email or t.subject or t.client_id), email


def _check(tool: str, scope: str) -> None:
    t = get_access_token()
    if t is None or scope not in t.scopes:  # no principal at all = fail closed
        have = " ".join(t.scopes) if t else "none"
        raise ToolError(f"insufficient_scope: tool {tool!r} requires scope {scope!r}; this token has: {have}. "
                        f"Re-authorize with the {scope!r} scope.")


def enforce(mcp) -> None:
    """Wrap every registered tool so its scope is checked at call time. Unmapped tools fail closed."""
    for tool in mcp._tool_manager.list_tools():
        scope = TOOL_SCOPES.get(tool.name)
        fn = tool.fn

        def make(fn=fn, name=tool.name, scope=scope):
            def need():
                if scope is None:
                    raise ToolError(f"insufficient_scope: tool {name!r} has no scope mapping")
                _check(name, scope)
            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def aw(*a, **kw):
                    need()
                    return await fn(*a, **kw)
                return aw

            @functools.wraps(fn)
            def sw(*a, **kw):
                need()
                return fn(*a, **kw)
            return sw
        tool.fn = make()
