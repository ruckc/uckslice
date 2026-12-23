"""Connected MCP apps: the OAuth grants (token families) the logged-in user approved, and revoking them.

A grant is one consent: the authorization code, the access tokens and the rotating refresh tokens minted from it share
a family_id. Its public id is a hash of the family_id, so nothing here can be replayed."""
import hashlib
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request

from . import identity

router = APIRouter(prefix="/api/mcp", tags=["mcp"])


def _gid(family: str) -> str:
    return hashlib.sha256(("grant:" + family).encode()).hexdigest()[:16]


def _subject(request: Request) -> str:
    u = identity.request_user(request)
    if not u:
        raise HTTPException(401, "authentication required")
    return f"{u['provider']}:{u['sub']}"


def _grants(request: Request) -> list[dict]:
    db, now = request.app.state.db, int(time.time())
    rows = db.all("SELECT family_id, client_id, kind, scopes, expires_at, revoked, created_at FROM oauth_tokens "
                  "WHERE subject=? ORDER BY created_at", (_subject(request),))
    prov = request.app.state.oauth
    out: dict[str, dict] = {}
    for r in rows:
        g = out.setdefault(r["family_id"], {
            "id": _gid(r["family_id"]), "client_id": r["client_id"], "scopes": r["scopes"].split(),
            "connected_at": r["created_at"], "last_used_at": r["created_at"], "active": False, "family": r["family_id"]})
        g["last_used_at"] = r["created_at"]
        if r["kind"] == "refresh" and not r["revoked"] and r["expires_at"] > now:
            g["active"] = True
    for g in out.values():
        c = prov.client_sync(g["client_id"])
        g["client_name"] = c.client_name if c and c.client_name else (urlsplit(g["client_id"]).hostname or g["client_id"])
    return sorted(out.values(), key=lambda g: (not g["active"], str(g["last_used_at"])), reverse=False)


async def _warm_names(request: Request) -> None:
    """Fetch the metadata documents of this user's apps (cached for an hour) so their names show after a restart."""
    prov = request.app.state.oauth
    rows = request.app.state.db.all("SELECT DISTINCT client_id FROM oauth_tokens WHERE subject=?", (_subject(request),))
    for r in rows[:20]:
        if prov.client_sync(r["client_id"]) is None:
            await prov.get_client(r["client_id"])


@router.get("/server")
def server(request: Request):
    """What a user needs to connect an MCP client: the server URL and the scopes."""
    cfg = request.app.state.auth_cfg
    from .config import ALL_SCOPES
    return {"url": cfg.mcp_resource, "scopes": list(ALL_SCOPES)}


@router.get("/clients")
async def list_clients(request: Request):
    """The MCP apps this user connected (active first)."""
    await _warm_names(request)
    return [{k: v for k, v in g.items() if k != "family"} for g in _grants(request)]


@router.delete("/clients/{gid}", status_code=204)
def revoke(gid: str, request: Request):
    """Disconnect: revoke every token of that grant; the app must sign in again."""
    g = next((g for g in _grants(request) if g["id"] == gid), None)
    if not g:
        raise HTTPException(404, "no such connected app")
    request.app.state.db.execute("UPDATE oauth_tokens SET revoked=TRUE WHERE family_id=?", (g["family"],))
