"""In-process fake OIDC provider: discovery, JWKS (RSA), token endpoint. Used via httpx.ASGITransport."""
import base64
import hashlib
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

ISSUER = "https://idp.test"


def _kp():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeIdP:
    def __init__(self, issuer=ISSUER, client_id="uck-client", kid="k1"):
        self.issuer, self.client_id, self.kid = issuer, client_id, kid
        self.key = _kp()
        self.codes: dict[str, dict] = {}
        self.fail_token = False
        self.iss_param = False  # advertise authorization_response_iss_parameter_supported (RFC 9207)
        self.token_requests: list[dict] = []  # form fields (+ "basic" auth header) of each /token call
        self.app = Starlette(routes=[
            Route("/.well-known/openid-configuration", self.discovery),
            Route("/jwks", self.jwks),
            Route("/token", self.token, methods=["POST"]),
            Route("/userinfo", self.userinfo),
        ])

    def sign(self, claims: dict, key=None, kid=None) -> str:
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": kid or self.kid})

    def id_claims(self, nonce, **over) -> dict:
        now = int(time.time())
        c = {"iss": self.issuer, "aud": self.client_id, "sub": "sub-123", "email": "alice@example.com",
             "email_verified": True, "name": "Alice", "picture": "https://idp.test/a.png", "iat": now,
             "exp": now + 300, "nonce": nonce}
        c.update(over)
        return {k: v for k, v in c.items() if v is not None}

    def issue_code(self, code_challenge, claims) -> str:
        code = f"code-{len(self.codes)}"
        self.codes[code] = {"challenge": code_challenge, "claims": claims}
        return code

    async def discovery(self, request):
        return JSONResponse({"issuer": self.issuer, "authorization_endpoint": f"{self.issuer}/authorize",
                             "token_endpoint": f"{self.issuer}/token", "jwks_uri": f"{self.issuer}/jwks",
                             "userinfo_endpoint": f"{self.issuer}/userinfo",
                             **({"authorization_response_iss_parameter_supported": True} if self.iss_param else {})})

    async def jwks(self, request):
        jwk = RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        return JSONResponse({"keys": [{**jwk, "kid": self.kid, "use": "sig", "alg": "RS256"}]})

    async def userinfo(self, request):
        return JSONResponse({})

    async def token(self, request):
        f = await request.form()
        self.token_requests.append({**dict(f), "basic": request.headers.get("authorization")})
        rec = self.codes.pop(f.get("code", ""), None)
        if self.fail_token or not rec:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        want = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if want != rec["challenge"] or f.get("redirect_uri", "").endswith("/auth/fake/callback") is False:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        return JSONResponse({"access_token": "up-at", "token_type": "Bearer", "id_token": self.sign(rec["claims"])})
