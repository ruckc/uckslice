"""Stateless signed cookies (HS256 JWTs via PyJWT): the login session and the short-lived login-flow state."""
import time

import jwt

SESSION_COOKIE = "uckslice_session"
FLOW_COOKIE = "uckslice_oidc"
FLOW_TTL = 600


class Signer:
    def __init__(self, secret: str):
        self.secret = secret

    def sign(self, kind: str, data: dict, ttl: int) -> str:
        now = int(time.time())
        return jwt.encode({**data, "typ_": kind, "iat": now, "exp": now + ttl}, self.secret, algorithm="HS256")

    def load(self, kind: str, token: str | None) -> dict | None:
        if not token:
            return None
        try:
            d = jwt.decode(token, self.secret, algorithms=["HS256"], options={"require": ["exp", "iat"]})
        except jwt.PyJWTError:
            return None
        return d if d.get("typ_") == kind else None
