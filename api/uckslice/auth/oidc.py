"""Generic OIDC client (one per upstream provider): discovery, JWKS-verified JWTs, code exchange, userinfo.

PyJWT (+cryptography) rather than authlib: we only need discovery + JWKS signature/claim verification
and three plain HTTP calls, PyJWT is already in the dependency tree (the mcp SDK depends on it), and a thin
module on httpx is easier to audit and to test against an in-process fake IdP than a full OAuth framework."""
import asyncio
import time
from pathlib import Path

import httpx
import jwt

from .config import Provider

ASYMMETRIC_ALGS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]
DISCOVERY_TTL = 3600
JWKS_TTL = 3600
JWKS_MIN_REFRESH = 30  # seconds between forced refreshes (unknown kid)


class OIDCError(Exception):
    """IdP unreachable/misbehaving or a token failed verification."""


class OIDC:
    def __init__(self, provider: Provider, callback_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self.p = provider
        self.callback_url = callback_url
        self.transport = transport
        self._disc: dict | None = None
        self._disc_at = 0.0
        self._jwks: jwt.PyJWKSet | None = None
        self._jwks_at = 0.0
        self._lock = asyncio.Lock()

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=10, follow_redirects=False)

    async def _get_json(self, url: str) -> dict:
        try:
            async with self._client() as c:
                r = await c.get(url, headers={"Accept": "application/json"})
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise OIDCError(f"cannot fetch {url}: {e}") from e

    async def discovery(self) -> dict:
        if self._disc and time.time() - self._disc_at < DISCOVERY_TTL:
            return self._disc
        url = self.p.issuer.rstrip("/") + "/.well-known/openid-configuration"
        d = await self._get_json(url)
        if str(d.get("issuer", "")).rstrip("/") != self.p.issuer.rstrip("/"):
            raise OIDCError(f"discovery issuer {d.get('issuer')!r} does not match configured issuer")
        for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not d.get(k):
                raise OIDCError(f"discovery document lacks {k}")
        self._disc, self._disc_at = d, time.time()
        return d

    async def _keyset(self, force: bool = False) -> jwt.PyJWKSet:
        async with self._lock:
            age = time.time() - self._jwks_at
            if self._jwks is None or age > JWKS_TTL or (force and age > JWKS_MIN_REFRESH):
                d = await self.discovery()
                self._jwks = jwt.PyJWKSet.from_dict(await self._get_json(d["jwks_uri"]))
                self._jwks_at = time.time()
            return self._jwks

    async def _signing_key(self, token: str):
        try:
            hdr = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise OIDCError(f"malformed token: {e}") from e
        alg = hdr.get("alg")
        if alg not in ASYMMETRIC_ALGS:
            raise OIDCError(f"unsupported token algorithm {alg!r}")
        kid = hdr.get("kid")
        for force in (False, True):
            ks = await self._keyset(force)
            keys = [k for k in ks.keys if (kid is None or k.key_id == kid) and k.public_key_use in (None, "sig")]
            if keys and (kid is not None or len(ks.keys) == 1):
                return alg, keys[0].key
        raise OIDCError(f"no JWKS key for kid {kid!r}")

    async def verify_jwt(self, token: str, audience: str | list[str], nonce: str | None = None) -> dict:
        """Verify signature, iss, aud, exp (and nonce for ID tokens). Raises OIDCError."""
        alg, key = await self._signing_key(token)
        d = await self.discovery()
        try:
            claims = jwt.decode(token, key, algorithms=[alg], audience=audience, issuer=d["issuer"], leeway=30,
                                options={"require": ["exp", "iss", "aud"]})
        except jwt.PyJWTError as e:
            raise OIDCError(f"token rejected: {e}") from e
        if nonce is not None and claims.get("nonce") != nonce:
            raise OIDCError("token rejected: nonce mismatch")
        return claims

    async def verify_id_token(self, token: str, nonce: str) -> dict:
        claims = await self.verify_jwt(token, self.p.client_id, nonce)
        aud = claims["aud"]
        if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != self.p.client_id:
            raise OIDCError("token rejected: azp does not match client_id")
        if not claims.get("sub"):
            raise OIDCError("token rejected: no sub")
        return claims

    async def exchange_code(self, code: str, code_verifier: str) -> dict:
        d = await self.discovery()
        data = {"grant_type": "authorization_code", "code": code, "redirect_uri": self.callback_url,
                "client_id": self.p.client_id, "code_verifier": code_verifier}
        auth = None
        if self.p.client_assertion_file:
            # re-read every time: the kubelet rotates the projected token
            try:
                assertion = Path(self.p.client_assertion_file).read_text().strip()
            except OSError as e:
                raise OIDCError(f"cannot read the client assertion: {e}") from e
            data["client_assertion_type"] = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
            data["client_assertion"] = assertion
        elif self.p.client_secret:
            auth = httpx.BasicAuth(self.p.client_id, self.p.client_secret)
            data.pop("client_id")
        try:
            async with self._client() as c:
                r = await c.post(d["token_endpoint"], data=data, auth=auth, headers={"Accept": "application/json"})
            if r.status_code != 200:
                raise OIDCError(f"token endpoint returned {r.status_code}")
            body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise OIDCError(f"token exchange failed: {e}") from e
        if "id_token" not in body:
            raise OIDCError("token response has no id_token")
        return body

    async def userinfo(self, access_token: str) -> dict:
        d = await self.discovery()
        if not d.get("userinfo_endpoint"):
            return {}
        try:
            async with self._client() as c:
                r = await c.get(d["userinfo_endpoint"], headers={"Authorization": f"Bearer {access_token}"})
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError):
            return {}
