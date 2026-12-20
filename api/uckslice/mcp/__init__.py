"""MCP server (Streamable HTTP) mounted at /mcp on the FastAPI app, gated by bearer tokens."""
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import readiness, tokens
from . import control, slicing
from .common import Deps

INSTRUCTIONS = (
    "uckslice: slice models and control 3D printers. Tools touching a physical printer are annotated; "
    "destructive ones need confirm=true and the user's explicit approval. send_job_to_printer never starts a print."
)


def build_server(app) -> MCPServer:
    mcp = MCPServer("uckslice", instructions=INSTRUCTIONS)
    deps = Deps(app)
    slicing.register(mcp, deps)
    control.register(mcp, deps)
    return mcp


class BearerGate:
    """ASGI: require a valid `Authorization: Bearer <token>` (hashed lookup) before reaching the MCP app."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        hdrs = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        auth = hdrs.get("authorization", "")
        ok = False
        if auth[:7].lower() == "bearer " and auth[7:].strip():
            ok = tokens.verify_token(scope["app"].state.db, auth[7:].strip())
        if not ok:
            resp = JSONResponse({"error": "missing or invalid bearer token"}, status_code=401,
                                headers={"WWW-Authenticate": 'Bearer realm="uckslice"'})
            return await resp(scope, receive, send)
        await self.inner(scope, receive, send)


def mount_mcp(app) -> MCPServer:
    """Add /mcp and /api/tokens to `app` and run the MCP session manager inside the app lifespan."""
    mcp = build_server(app)
    inner = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        # Host/Origin allow-listing is for unauthenticated localhost servers; we sit behind a proxy with bearer auth.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    gate = BearerGate(inner)
    # Route accepts "/mcp" exactly; the inner app serves path "/mcp" (rewrite "/mcp/" for tolerant clients).
    app.router.routes.append(Route("/mcp", gate, methods=["GET", "POST", "DELETE"]))
    app.include_router(tokens.router)
    app.include_router(readiness.router)

    orig = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a):
        async with orig(a) as state:
            tokens.ensure_schema(a.state.db)
            readiness.bind(a.state.db)
            # a finished/failed/cancelled print leaves the bed dirty: a human must reset the machine
            a.state.watcher.on_print_end(
                lambda printer_id, outcome: readiness.mark_needs_reset(printer_id, f"print {outcome}"))
            async with mcp.session_manager.run():
                yield state

    app.router.lifespan_context = lifespan
    return mcp
