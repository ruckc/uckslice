"""uckslice as an OAuth 2.1 authorization server for MCP clients (the mcp SDK's OAuthAuthorizationServerProvider).

Why: Google (and many IdPs) cannot be an MCP resource server (opaque tokens, no dynamic client registration, audience
is the client id). So users log in upstream through the normal web session, and uckslice issues its own tokens:
opaque, SHA-256-hashed in the DB, audience <PUBLIC_URL>/mcp, scopes uckslice.read|slice|print.
Auth code + PKCE (S256 only, enforced by the SDK), rotating refresh tokens with reuse detection, revocation."""
import asyncio
import hashlib
import ipaddress
import logging
import secrets
import socket
import time
from urllib.parse import urlsplit

import httpx

import jwt
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      RefreshToken, RegistrationError, TokenError)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from .. import tokens
from . import identity
from .config import ALL_SCOPES, AuthConfig
from .oidc import OIDCError

log = logging.getLogger("uckslice.auth")
ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
CODE_TTL = 600
AUTHREQ_TTL = 600
MAX_CLIENTS = 1000
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
BAD_SCHEMES = {"javascript", "data", "file", "about", "blob", "vbscript", "ftp"}


CIMD_TTL = 3600
CIMD_MAX_BYTES = 32 * 1024
CIMD_CACHE_MAX = 500


def _public_host(host: str) -> bool:
    """SSRF guard for CIMD fetches: every resolved address must be globally routable."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def is_cimd_id(client_id: str) -> bool:
    u = urlsplit(client_id)
    return u.scheme == "https" and bool(u.hostname) and u.path not in ("", "/") and not u.fragment \
        and not u.username and not u.password


def h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_redirect_uri(uri: str) -> None:
    u = urlsplit(uri)
    if u.fragment or not u.scheme:
        raise RegistrationError("invalid_redirect_uri", "redirect URI must be absolute and have no fragment")
    if u.scheme == "https":
        return
    if u.scheme == "http":
        if u.hostname in LOOPBACK:
            return
        raise RegistrationError("invalid_redirect_uri", "http redirect URIs are only allowed for loopback")
    if u.scheme in BAD_SCHEMES or "." not in u.scheme and len(u.scheme) < 2:
        raise RegistrationError("invalid_redirect_uri", f"scheme {u.scheme!r} not allowed")
    # custom (private-use) schemes such as vscode:// or cursor:// are native-app redirects (RFC 8252 section 7.1)


class UckOAuthProvider:
    def __init__(self, app, cfg: AuthConfig, signer, oidc: dict):
        self.app, self.cfg, self.signer, self.oidc = app, cfg, signer, oidc

    @property
    def db(self):
        return self.app.state.db

    # ---- clients: Client ID Metadata Documents (client_id is an https URL that serves the metadata) ----
    # Dynamic registration (RFC 7591) is disabled; rows already in oauth_clients keep working.
    _cimd: dict = {}

    def client_sync(self, client_id: str) -> OAuthClientInformationFull | None:
        if is_cimd_id(client_id):
            hit = self._cimd.get(client_id)
            return hit[1] if hit and hit[0] > time.time() else None
        row = self.db.one("SELECT info FROM oauth_clients WHERE client_id=?", (client_id,))
        return OAuthClientInformationFull.model_validate_json(row["info"]) if row else None

    async def get_client(self, client_id: str):
        if not is_cimd_id(client_id):
            return self.client_sync(client_id)
        hit = self._cimd.get(client_id)
        if hit and hit[0] > time.time():
            return hit[1]
        try:
            info = await self._fetch_cimd(client_id)
        except Exception as e:  # noqa: BLE001 - any failure means "unknown client"
            log.warning("CIMD fetch for %s failed: %s", client_id, e)
            return None
        if len(self._cimd) >= CIMD_CACHE_MAX:
            self._cimd.clear()
        self._cimd[client_id] = (time.time() + CIMD_TTL, info)
        return info

    async def _fetch_cimd(self, client_id: str) -> OAuthClientInformationFull:
        host = urlsplit(client_id).hostname
        if not await asyncio.to_thread(_public_host, host):
            raise ValueError("host does not resolve to a public address")
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as c:
            async with c.stream("GET", client_id, headers={"Accept": "application/json"}) as r:
                if r.status_code != 200:
                    raise ValueError(f"HTTP {r.status_code}")
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > CIMD_MAX_BYTES:
                        raise ValueError("document too large")
        doc = __import__("json").loads(body)
        if doc.get("client_id") != client_id:
            raise ValueError("client_id in document does not match its URL")
        if doc.get("token_endpoint_auth_method", "none") != "none" or doc.get("client_secret"):
            raise ValueError("only public clients (token_endpoint_auth_method none) are supported")
        uris = doc.get("redirect_uris") or []
        if not uris:
            raise ValueError("redirect_uris required")
        for u in uris:
            check_redirect_uri(str(u))
        req = set((doc.get("scope") or "").split())
        if req - set(ALL_SCOPES):
            raise ValueError("unknown scopes")
        return OAuthClientInformationFull(
            client_id=client_id, client_name=str(doc.get("client_name") or client_id)[:100], redirect_uris=uris,
            token_endpoint_auth_method="none", grant_types=["authorization_code", "refresh_token"],
            response_types=["code"], scope=" ".join(sorted(req)) or " ".join(ALL_SCOPES))

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.redirect_uris:
            raise RegistrationError("invalid_redirect_uri", "at least one redirect URI is required")
        for u in client_info.redirect_uris:
            check_redirect_uri(str(u))
        req = set((client_info.scope or "").split())
        if req - set(ALL_SCOPES):
            raise RegistrationError("invalid_client_metadata", f"unknown scopes: {sorted(req - set(ALL_SCOPES))}")
        client_info.scope = " ".join(sorted(req)) or " ".join(ALL_SCOPES)
        if "authorization_code" not in client_info.grant_types:
            raise RegistrationError("invalid_client_metadata", "authorization_code grant is required")
        if (self.db.one("SELECT COUNT(*) AS n FROM oauth_clients") or {"n": 0})["n"] >= MAX_CLIENTS:
            raise RegistrationError("invalid_client_metadata", "too many registered clients")
        self.db.execute("INSERT INTO oauth_clients(client_id, info) VALUES(?,?)",
                        (client_info.client_id, client_info.model_dump_json()))

    # ---- authorization (login + consent happen in /auth/consent) ----
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        log.info("oauth authorize: client_id=%s redirect_uri=%s", client.client_id, params.redirect_uri)  # no codes/tokens
        if params.resource and params.resource.rstrip("/") != self.cfg.mcp_resource:
            raise AuthorizeError("invalid_target", f"resource must be {self.cfg.mcp_resource}")
        scopes = [s for s in (params.scopes or list(ALL_SCOPES))]
        if set(scopes) - set(ALL_SCOPES):
            raise AuthorizeError("invalid_scope", "unknown scope")
        req = self.signer.sign("authreq", {
            "client_id": client.client_id, "redirect_uri": str(params.redirect_uri), "state": params.state,
            "scopes": scopes, "code_challenge": params.code_challenge,
            "explicit": params.redirect_uri_provided_explicitly, "resource": self.cfg.mcp_resource}, AUTHREQ_TTL)
        return f"{self.cfg.public_url}/auth/consent?req={req}"

    def issue_code(self, ar: dict, user: dict) -> str:
        code = "uckac_" + secrets.token_urlsafe(32)
        self.db.execute(
            "INSERT INTO oauth_codes(code_hash, client_id, subject, email, scopes, redirect_uri, redirect_explicit, "
            "code_challenge, resource, expires_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (h(code), ar["client_id"], f"{user['provider']}:{user['sub']}", user.get("email"), " ".join(ar["scopes"]),
             ar["redirect_uri"], bool(ar["explicit"]), ar["code_challenge"], ar["resource"],
             int(time.time()) + CODE_TTL))
        return code

    async def load_authorization_code(self, client, authorization_code: str):
        row = self.db.one("SELECT * FROM oauth_codes WHERE code_hash=?", (h(authorization_code),))
        if not row or row["client_id"] != client.client_id:
            return None
        if row["used"]:  # replay: revoke everything minted from this code (RFC 6749 section 4.1.2)
            self.db.execute("UPDATE oauth_tokens SET revoked=TRUE WHERE family_id=?", (row["code_hash"],))
            return None
        return AuthorizationCode(code=authorization_code, scopes=row["scopes"].split(), expires_at=row["expires_at"],
                                 client_id=row["client_id"], code_challenge=row["code_challenge"],
                                 redirect_uri=row["redirect_uri"], redirect_uri_provided_explicitly=bool(row["redirect_explicit"]),
                                 resource=row["resource"], subject=row["subject"])

    def _issue(self, client_id: str, subject: str, scopes: list[str], family: str, resource: str | None) -> OAuthToken:
        u = self._user(subject)
        email, now = u.get("email") if u else None, int(time.time())
        at, rt = "uckat_" + secrets.token_urlsafe(32), "uckrt_" + secrets.token_urlsafe(32)
        for tok, kind, ttl in ((at, "access", ACCESS_TTL), (rt, "refresh", REFRESH_TTL)):
            self.db.execute(
                "INSERT INTO oauth_tokens(token_hash, kind, family_id, client_id, subject, email, scopes, resource, "
                "expires_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (h(tok), kind, family, client_id, subject, email, " ".join(scopes), resource, now + ttl))
        return OAuthToken(access_token=at, expires_in=ACCESS_TTL, scope=" ".join(scopes), refresh_token=rt)

    def _user(self, subject: str) -> dict | None:
        prov, _, sub = subject.partition(":")
        return identity.get_user(self.db, prov, sub)

    async def exchange_authorization_code(self, client, authorization_code: AuthorizationCode) -> OAuthToken:
        ch = h(authorization_code.code)
        self.db.execute("UPDATE oauth_codes SET used=TRUE WHERE code_hash=?", (ch,))
        return self._issue(client.client_id, authorization_code.subject, authorization_code.scopes, ch,
                           authorization_code.resource)

    # ---- refresh (rotating, with reuse detection) ----
    async def load_refresh_token(self, client, refresh_token: str):
        row = self.db.one("SELECT * FROM oauth_tokens WHERE token_hash=? AND kind='refresh'", (h(refresh_token),))
        if not row or row["client_id"] != client.client_id:
            return None
        if row["revoked"]:  # an already-rotated token came back: assume theft, kill the whole family
            self.db.execute("UPDATE oauth_tokens SET revoked=TRUE WHERE family_id=?", (row["family_id"],))
            return None
        return RefreshToken(token=refresh_token, client_id=row["client_id"], scopes=row["scopes"].split(),
                            expires_at=row["expires_at"], resource=row["resource"], subject=row["subject"])

    async def exchange_refresh_token(self, client, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        row = self.db.one("SELECT family_id FROM oauth_tokens WHERE token_hash=?", (h(refresh_token.token),))
        self.db.execute("UPDATE oauth_tokens SET revoked=TRUE WHERE token_hash=?", (h(refresh_token.token),))
        return self._issue(client.client_id, refresh_token.subject, scopes, row["family_id"], refresh_token.resource)

    async def revoke_token(self, token) -> None:
        row = self.db.one("SELECT family_id FROM oauth_tokens WHERE token_hash=?", (h(token.token),))
        if row:
            self.db.execute("UPDATE oauth_tokens SET revoked=TRUE WHERE family_id=?", (row["family_id"],))

    # ---- resource server side: every bearer presented to /mcp ----
    async def load_access_token(self, token: str) -> AccessToken | None:
        res = self.cfg.mcp_resource
        if token.startswith("uck_"):  # static personal access token
            rec = tokens.lookup_token(self.db, token)
            if not rec:
                return None
            return AccessToken(token=token, client_id=f"token:{rec['id']}", scopes=rec["scopes"] or list(ALL_SCOPES),
                               resource=res, subject=f"token:{rec['id']}",
                               claims={"iss": self.cfg.public_url, "kind": "static", "token_name": rec["name"]})
        if token.startswith("uckat_"):
            row = self.db.one("SELECT * FROM oauth_tokens WHERE token_hash=? AND kind='access' AND revoked=FALSE",
                              (h(token),))
            if not row or row["expires_at"] < time.time():
                return None
            return AccessToken(token=token, client_id=row["client_id"], scopes=row["scopes"].split(),
                               expires_at=row["expires_at"], resource=res, subject=row["subject"],
                               claims={"iss": self.cfg.public_url, "email": row["email"], "kind": "oauth"})
        if self.cfg.trust_upstream and token.count(".") == 2:
            return await self._upstream(token)
        return None

    async def _upstream(self, token: str) -> AccessToken | None:
        """Opt-in (UCKSLICE_MCP_TRUST_UPSTREAM=1): accept JWT access tokens minted by a configured upstream IdP
        for this resource. Verified like any resource server: JWKS signature, iss, exp, aud."""
        try:
            iss = jwt.decode(token, options={"verify_signature": False}).get("iss")
        except jwt.PyJWTError:
            return None
        for p in self.cfg.providers:
            if p.issuer.rstrip("/") != str(iss).rstrip("/"):
                continue
            try:
                claims = await self.oidc[p.id].verify_jwt(token, self.cfg.upstream_audiences)
            except OIDCError as e:
                log.info("upstream token rejected: %s", e)
                return None
            if not p.allows(claims):
                return None
            sc = claims.get("scope") or claims.get("scp") or []
            scopes = sc.split() if isinstance(sc, str) else list(sc)
            return AccessToken(token=token, client_id=str(claims.get("azp") or claims.get("client_id") or p.id),
                               scopes=scopes, expires_at=int(claims["exp"]), resource=self.cfg.mcp_resource,
                               subject=f"{p.id}:{claims['sub']}",
                               claims={"iss": claims["iss"], "email": claims.get("email"), "kind": "upstream"})
        return None
