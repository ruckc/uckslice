"""Auth configuration, read from the environment (see docs/auth.md)."""
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx

log = logging.getLogger("uckslice.auth")

SCOPE_READ = "uckslice.read"
SCOPE_SLICE = "uckslice.slice"
SCOPE_PRINT = "uckslice.print"
ALL_SCOPES = (SCOPE_READ, SCOPE_SLICE, SCOPE_PRINT)


class AuthConfigError(RuntimeError):
    pass


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def _csv(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").replace(";", ",").split(",") if x.strip()]


GOOGLE_ISSUER = "https://accounts.google.com"


@dataclass
class Provider:
    id: str
    label: str
    issuer: str
    client_id: str
    client_secret: str | None = None
    # a file holding a JWT client assertion, re-read for every token request (auth.ruck.io: the pod's projected
    # ServiceAccount token, audience = the issuer; sent as client_assertion, jwt-bearer type)
    client_assertion_file: str | None = None
    scopes: str = "openid email profile"
    allowed_subs: list[str] = field(default_factory=list)  # exact `sub` values (opaque ids, safe to configure)
    allowed_emails: list[str] = field(default_factory=list)  # exact, or "*@domain.tld"
    allowed_domains: list[str] = field(default_factory=list)  # matched against the `hd` (hosted domain) claim
    allowed_groups: list[str] = field(default_factory=list)
    groups_claim: str = "groups"

    @property
    def has_allow_rules(self) -> bool:
        return bool(self.allowed_emails or self.allowed_domains or self.allowed_groups or self.allowed_subs)

    def _truthy_claim(self, v) -> bool:
        return v is True or (isinstance(v, str) and v.lower() == "true")

    def allows(self, claims: dict) -> bool:
        """Deny by default when any rule is configured; with no rules every authenticated user is allowed."""
        if not self.has_allow_rules:
            return True
        if claims.get("sub") and str(claims["sub"]) in self.allowed_subs:
            return True
        email = str(claims.get("email") or "").lower()
        if email and self._truthy_claim(claims.get("email_verified")):
            for rule in self.allowed_emails:
                if rule == email or (rule.startswith("*@") and email.endswith(rule[1:])):
                    return True
        hd = str(claims.get("hd") or "").lower()
        if hd and hd in self.allowed_domains and (not email or self._truthy_claim(claims.get("email_verified"))):
            return True
        groups = claims.get(self.groups_claim) or []
        if isinstance(groups, str):
            groups = [g.strip() for g in groups.split(",")]
        return any(g in self.allowed_groups for g in groups)


def _provider_from_env(pid: str, e) -> Provider:
    pre = "UCKSLICE_OIDC_" + pid.upper().replace("-", "_") + "_"

    def g(k, default=None):
        return (e.get(pre + k) or "").strip() or default

    return Provider(
        id=pid, label=g("LABEL", {"google": "Google", "ruckio": "ruck.io"}.get(pid, pid)),
        issuer=g("ISSUER", GOOGLE_ISSUER if pid == "google" else ""), client_id=g("CLIENT_ID", ""),
        client_secret=e.get(pre + "CLIENT_SECRET") or None, client_assertion_file=g("CLIENT_ASSERTION_FILE"),
        scopes=g("SCOPES", "openid email profile"), allowed_subs=_csv(e.get(pre + "ALLOWED_SUBS")),
        allowed_emails=[x.lower() for x in _csv(e.get(pre + "ALLOWED_EMAILS"))],
        allowed_domains=[x.lower() for x in _csv(e.get(pre + "ALLOWED_DOMAINS"))],
        allowed_groups=_csv(e.get(pre + "ALLOWED_GROUPS")), groups_claim=g("GROUPS_CLAIM", "groups"))


@dataclass
class AuthConfig:
    public_url: str = ""
    providers: list[Provider] = field(default_factory=list)
    session_secret: str | None = None
    session_ttl: int = 8 * 3600
    mcp_audience: str | None = None  # audience required of upstream JWTs (UCKSLICE_MCP_TRUST_UPSTREAM only)
    trust_upstream: bool = False
    # test seam: route all IdP HTTP traffic through this transport (e.g. an in-process fake IdP)
    transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env=None) -> "AuthConfig":
        e = os.environ if env is None else env
        ids = [x.lower() for x in _csv(e.get("UCKSLICE_OIDC_PROVIDERS"))]
        return cls(
            public_url=(e.get("UCKSLICE_PUBLIC_URL") or "").strip().rstrip("/"),
            providers=[_provider_from_env(i, e) for i in ids],
            session_secret=e.get("UCKSLICE_SESSION_SECRET") or None,
            session_ttl=int(e.get("UCKSLICE_SESSION_TTL") or 8 * 3600),
            mcp_audience=(e.get("UCKSLICE_MCP_AUDIENCE") or "").strip() or None,
            trust_upstream=_truthy(e.get("UCKSLICE_MCP_TRUST_UPSTREAM")),
        )

    def provider(self, pid: str | None) -> Provider | None:
        return next((p for p in self.providers if p.id == pid), None)

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.lower().startswith("https://")

    @property
    def origin(self) -> str:
        u = urlsplit(self.public_url)
        return f"{u.scheme}://{u.netloc}"

    def callback_url(self, provider_id: str) -> str:
        """Redirect URI registered at each upstream IdP: <PUBLIC_URL>/auth/<provider>/callback."""
        return f"{self.public_url}/auth/{provider_id}/callback"

    @property
    def mcp_resource(self) -> str:
        return f"{self.public_url}/mcp"

    @property
    def upstream_audiences(self) -> list[str]:
        return [self.mcp_audience] if self.mcp_audience else [self.mcp_resource]

    def problems(self) -> list[str]:
        """What is missing. Authentication is always required: any entry here stops startup."""
        out = []
        if not self.public_url or urlsplit(self.public_url).scheme not in ("http", "https"):
            out.append("UCKSLICE_PUBLIC_URL (absolute http(s) URL, e.g. https://slicer.example.com) is required")
        if not self.session_secret:
            out.append("UCKSLICE_SESSION_SECRET (>= 32 random characters) is required")
        elif len(self.session_secret) < 32:
            out.append("UCKSLICE_SESSION_SECRET must be at least 32 characters")
        if not self.providers:
            out.append("UCKSLICE_OIDC_PROVIDERS must list at least one provider (e.g. 'google')")
        for p in self.providers:
            pre = "UCKSLICE_OIDC_" + p.id.upper().replace("-", "_") + "_"
            if not p.issuer:
                out.append(f"{pre}ISSUER is required")
            if not p.client_id:
                out.append(f"{pre}CLIENT_ID is required")
            if not p.client_secret and p.id == "google":
                out.append(f"{pre}CLIENT_SECRET is required for Google")
        return out

    def validate(self) -> None:
        """Refuse to start unless auth is fully configured; warn about weak-but-allowed setups."""
        probs = self.problems()
        if probs:
            raise AuthConfigError("authentication is required but not configured: " + "; ".join(probs))
        for p in self.providers:
            if not p.has_allow_rules:
                log.warning("OIDC provider %r has NO allow rule (ALLOWED_EMAILS/_DOMAINS/_GROUPS/_SUBS): every user who "
                            "can authenticate there is allowed in. Configure one.", p.id)
        if self.public_url.startswith("http://") and urlsplit(self.public_url).hostname not in ("localhost", "127.0.0.1"):
            log.warning("UCKSLICE_PUBLIC_URL is plain http: session cookies are not marked Secure.")
