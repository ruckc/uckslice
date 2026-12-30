"""MCP server (Streamable HTTP) mounted at /mcp on the FastAPI app; OAuth 2.1 resource server + authorization server."""
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from starlette.routing import Route

from .. import readiness
from ..auth import grants
from ..auth import mcp_scopes
from ..auth.config import ALL_SCOPES
from . import calibration_tools, catalog_tools, cnc_tools, control, laser_tools, overprint_tools, slicing
from .common import Deps

INSTRUCTIONS = (
    "uckslice: slice models and control 3D printers. Tools touching a physical printer are annotated; "
    "destructive ones need confirm=true and the user's explicit approval. send_job_to_printer never starts a print."
)


def _advertise_cimd() -> None:
    """Add client_id_metadata_document_supported to the SDK's RFC 8414 metadata."""
    from mcp.server.auth import routes as r
    if getattr(r.build_metadata, "_cimd", False):
        return
    orig = r.build_metadata

    def build(*a, **kw):
        m = orig(*a, **kw)
        m.client_id_metadata_document_supported = True
        # public clients only (PKCE, no secret): CIMD clients use token_endpoint_auth_method none
        m.token_endpoint_auth_methods_supported = ["none"]
        m.revocation_endpoint_auth_methods_supported = ["none"]
        return m
    build._cimd = True
    r.build_metadata = build


def build_server(app) -> MCPServer:
    cfg = app.state.auth_cfg
    _advertise_cimd()
    mcp = MCPServer(
        "uckslice", instructions=INSTRUCTIONS, auth_server_provider=app.state.oauth,
        auth=AuthSettings(
            issuer_url=cfg.public_url, resource_server_url=cfg.mcp_resource, required_scopes=[],
            scopes_supported=list(ALL_SCOPES), validate_token_resource=True,
            # CIMD only: clients are identified by an https metadata-document URL; no /register endpoint.
            client_registration_options=ClientRegistrationOptions(
                enabled=False, valid_scopes=list(ALL_SCOPES), default_scopes=list(ALL_SCOPES)),
            revocation_options=RevocationOptions(enabled=True)))
    deps = Deps(app)
    slicing.register(mcp, deps)
    control.register(mcp, deps)
    catalog_tools.register(mcp, deps)
    calibration_tools.register(mcp, deps)
    laser_tools.register(mcp, deps)
    cnc_tools.register(mcp, deps)
    overprint_tools.register(mcp, deps)
    mcp_scopes.enforce(mcp)
    return mcp


def mount_mcp(app) -> MCPServer:
    """Add /mcp and /api/mcp (connected apps) to `app` and run the MCP session manager inside the app lifespan."""
    mcp = build_server(app)
    inner = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        # Host/Origin allow-listing is for unauthenticated localhost servers; we sit behind a proxy with bearer auth.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    # The SDK app owns /mcp (401 + WWW-Authenticate resource_metadata, scope challenges) and the OAuth server
    # endpoints (/authorize /token /register /revoke, discovery metadata). Serve those from the root app.
    app.router.routes.append(Route("/mcp", inner, methods=["GET", "POST", "DELETE"]))
    for r in inner.routes:
        if getattr(r, "path", None) != "/mcp":
            app.router.routes.append(r)
        if getattr(r, "path", "") == "/.well-known/oauth-protected-resource/mcp":  # RFC 9728 root alias
            app.router.routes.append(Route("/.well-known/oauth-protected-resource", r.endpoint, methods=list(r.methods)))
    app.include_router(grants.router)
    app.include_router(readiness.router)

    orig = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a):
        async with orig(a) as state:
            readiness.bind(a.state.db)  # uckprint flips readiness to needs_reset when a print ends
            async with mcp.session_manager.run():
                yield state

    app.router.lifespan_context = lifespan
    return mcp
