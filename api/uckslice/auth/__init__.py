"""Authentication for uckslice: always on. See docs/auth.md."""
from fastapi import FastAPI

from . import schema
from .config import AuthConfig, AuthConfigError
from .middleware import AuthMiddleware
from .oauth import UckOAuthProvider
from .oidc import OIDC
from .routes import router
from .session import Signer

__all__ = ["AuthConfig", "AuthConfigError", "install"]


def install(app: FastAPI, cfg: AuthConfig | None = None) -> AuthConfig:
    """Validate config (raises AuthConfigError: the app refuses to start unconfigured) and wire up auth."""
    cfg = cfg or AuthConfig.from_env()
    cfg.validate()
    app.state.auth_cfg = cfg
    app.state.signer = Signer(cfg.session_secret)
    app.state.oidc = {p.id: OIDC(p, cfg.callback_url, cfg.transport) for p in cfg.providers}
    app.state.oauth = UckOAuthProvider(app, cfg, app.state.signer, app.state.oidc)
    app.include_router(router)
    app.add_middleware(AuthMiddleware)
    return cfg


ensure_schema = schema.ensure_schema
