"""Pure-ASGI gate: deny by default. Only the paths below are reachable without a session.

The web UI is a static SvelteKit shell served by nginx (no data in it); every byte of data comes from /api, which
is gated here. /mcp has its own bearer/OAuth gate (WWW-Authenticate challenge), and the OAuth endpoints
authenticate clients themselves."""
import json

from starlette.responses import JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .session import SESSION_COOKIE

PUBLIC_EXACT = {"/api/health", "/mcp", "/authorize", "/token", "/register", "/revoke"}
PUBLIC_PREFIXES = ("/auth/", "/.well-known/", "/mcp/")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_HEADER = "x-requested-with"


def is_public(path: str) -> bool:
    return path in PUBLIC_EXACT or path.startswith(PUBLIC_PREFIXES)


def _cookie(headers: dict[str, str], name: str) -> str | None:
    for part in headers.get("cookie", "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return None


class AuthMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        app = scope["app"]
        cfg, signer = app.state.auth_cfg, app.state.signer
        path, method = scope["path"], scope["method"]
        headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}

        sess = signer.load("session", _cookie(headers, SESSION_COOKIE))
        user = {k: sess.get(k) for k in ("provider", "sub", "email", "name", "picture")} if sess else None
        scope.setdefault("state", {})["user"] = user

        cookie_gated = path.startswith("/api/") or path == "/auth/logout"
        if not user and not is_public(path):
            accepts_html = "text/html" in headers.get("accept", "")
            if method == "GET" and accepts_html:
                from urllib.parse import quote
                qs = scope.get("query_string", b"").decode()
                nxt = path + ("?" + qs if qs else "")
                return await RedirectResponse("/auth/login?next=" + quote(nxt, safe=""), status_code=302)(scope, receive, send)
            return await JSONResponse({"detail": "authentication required"}, status_code=401)(scope, receive, send)

        if method in UNSAFE and cookie_gated:
            origin = headers.get("origin")
            if (origin and origin != cfg.origin) or not headers.get(CSRF_HEADER):
                return await JSONResponse({"detail": "CSRF check failed: send X-Requested-With from the same origin"},
                                          status_code=403)(scope, receive, send)
        await self.app(scope, receive, send)
