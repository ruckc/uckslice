"""/auth/* (login, callback, logout, me, consent) and /api/health. Web login is a backend-for-frontend
authorization-code + PKCE flow against the provider the user picked; the browser only ever holds a signed cookie."""
import base64
import hashlib
import hmac
import html
import logging
import secrets
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import identity
from .config import ALL_SCOPES, AuthConfig
from .oidc import OIDCError
from .session import FLOW_COOKIE, FLOW_TTL, SESSION_COOKIE

log = logging.getLogger("uckslice.auth")
router = APIRouter()

SCOPE_HELP = {
    "uckslice.read": "List printers, profiles and jobs; read job status, G-code previews and printer status",
    "uckslice.slice": "Upload models, start slice jobs, and send finished G-code to a printer (never starts a print)",
    "uckslice.print": "START PRINTS on physical printers and ask a human operator to act",
}


def page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title><style>body{{font:16px system-ui;max-width:34rem;margin:4rem auto;"
        "padding:0 1rem}a.btn,button{display:block;width:100%;box-sizing:border-box;margin:.5rem 0;padding:.7rem;"
        "text-align:center;border:1px solid #888;border-radius:.4rem;background:#f4f4f4;color:#111;font:inherit;"
        "text-decoration:none;cursor:pointer}code{background:#eee;padding:0 .2em}li{margin:.4rem 0}</style>"
        f"<h1>{html.escape(title)}</h1>{body}", status_code=status, headers={"Cache-Control": "no-store"})


def safe_next(n: str | None) -> str:
    """Only same-origin relative paths: blocks open redirects (//evil, /\\evil, https://evil)."""
    if not n or not n.startswith("/") or n.startswith("//") or "\\" in n or any(ord(c) < 32 for c in n):
        return "/"
    return n


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _cfg(request: Request) -> AuthConfig:
    return request.app.state.auth_cfg


def _set_cookie(resp: Response, cfg: AuthConfig, name: str, value: str, max_age: int, path: str) -> None:
    resp.set_cookie(name, value, max_age=max_age, path=path, httponly=True, samesite="lax", secure=cfg.secure_cookies)


@router.get("/api/health")
def health():
    return {"status": "ok"}


@router.get("/auth/providers")
def providers(request: Request):
    cfg = _cfg(request)
    return {"auth": "oidc", "providers": [{"id": p.id, "label": p.label} for p in cfg.providers]}


@router.get("/auth/login")
async def login(request: Request, provider: str | None = None, next: str | None = None):
    cfg = _cfg(request)
    nxt = safe_next(next)
    if provider is None:
        if len(cfg.providers) == 1:
            provider = cfg.providers[0].id
        else:
            links = "".join(f'<a class=btn href="/auth/login?provider={quote(p.id)}&next={quote(nxt, safe="")}">'
                            f"Sign in with {html.escape(p.label)}</a>" for p in cfg.providers)
            return page("Sign in to uckslice", links)
    prov = cfg.provider(provider)
    if not prov:
        return page("Unknown provider", "<p>That sign-in provider is not configured.</p>", 400)
    try:
        disc = await request.app.state.oidc[prov.id].discovery()
    except OIDCError as e:
        log.error("login: provider %s unavailable: %s", prov.id, e)
        return page("Sign-in unavailable", "<p>The identity provider could not be reached. Try again shortly.</p>", 502)
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = _b64u(hashlib.sha256(verifier.encode()).digest())
    q = {"response_type": "code", "client_id": prov.client_id, "redirect_uri": cfg.callback_url(prov.id),
         "scope": prov.scopes, "state": state, "nonce": nonce, "code_challenge": challenge,
         "code_challenge_method": "S256"}
    resp = RedirectResponse(disc["authorization_endpoint"] + ("&" if "?" in disc["authorization_endpoint"] else "?")
                            + urlencode(q), status_code=302)
    flow = request.app.state.signer.sign(
        "flow", {"state": state, "nonce": nonce, "verifier": verifier, "next": nxt, "provider": prov.id}, FLOW_TTL)
    _set_cookie(resp, cfg, FLOW_COOKIE, flow, FLOW_TTL, "/auth")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.get("/auth/{provider}/callback")
async def callback(request: Request, provider: str, code: str | None = None, state: str | None = None,
                   error: str | None = None, iss: str | None = None):
    cfg, st = _cfg(request), request.app.state
    flow = st.signer.load("flow", request.cookies.get(FLOW_COOKIE))
    if not flow or not state or not hmac.compare_digest(str(flow["state"]), state):
        return page("Sign-in failed", "<p>The sign-in attempt is invalid or expired. <a href='/auth/login'>Try again</a>.</p>", 400)
    if flow["provider"] != provider:
        return page("Sign-in failed", "<p>The sign-in attempt is invalid or expired. <a href='/auth/login'>Try again</a>.</p>", 400)
    if error or not code:
        log.warning("login: provider returned error %r", error)
        return page("Sign-in failed", "<p>The identity provider refused the sign-in.</p>", 400)
    prov, oidc = cfg.provider(flow["provider"]), st.oidc.get(flow["provider"])
    if not prov or not oidc:
        return page("Sign-in failed", "<p>Unknown provider.</p>", 400)
    try:
        # RFC 9207: the authorization response names its issuer (mix-up defence); required when advertised
        disc = await oidc.discovery()
        if iss is not None and iss.rstrip("/") != str(disc["issuer"]).rstrip("/"):
            raise OIDCError(f"authorization response from issuer {iss!r}")
        if iss is None and disc.get("authorization_response_iss_parameter_supported"):
            raise OIDCError("authorization response has no iss")
        tok = await oidc.exchange_code(code, flow["verifier"])
        claims = await oidc.verify_id_token(tok["id_token"], flow["nonce"])
        if (prov.allowed_groups and claims.get(prov.groups_claim) is None) or not claims.get("email"):
            for k, v in (await oidc.userinfo(tok.get("access_token", ""))).items():
                claims.setdefault(k, v)
    except OIDCError as e:
        log.warning("login rejected (%s): %s", prov.id, e)
        return page("Sign-in failed", "<p>The identity provider's response could not be verified.</p>", 400)
    if not prov.allows(claims):
        log.warning("login denied by allow-list: provider=%s sub=%s email=%s", prov.id, claims["sub"], claims.get("email"))
        return page("Access denied", "<p>Your account is not allowed to use this application.</p>", 403)
    email, name = claims.get("email"), claims.get("name") or claims.get("preferred_username") or claims.get("email")
    picture = claims.get("picture") if isinstance(claims.get("picture"), str) and len(claims["picture"]) < 500 else None
    identity.upsert_user(st.db, prov.id, claims["sub"], email, name, picture)
    sess = st.signer.sign("session", {"provider": prov.id, "sub": claims["sub"], "email": email, "name": name,
                                      "picture": picture}, cfg.session_ttl)
    resp = RedirectResponse(safe_next(flow.get("next")), status_code=302)
    _set_cookie(resp, cfg, SESSION_COOKIE, sess, cfg.session_ttl, "/")
    resp.delete_cookie(FLOW_COOKIE, path="/auth")
    return resp


@router.post("/auth/logout")
def logout(request: Request):
    cfg = _cfg(request)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=cfg.secure_cookies)
    return resp


@router.get("/auth/me")
def me(request: Request):
    cfg = _cfg(request)
    u = identity.request_user(request)
    if not u:
        return JSONResponse({"auth": "oidc", "user": None}, status_code=401)
    return {"auth": "oidc", "user": {k: u.get(k) for k in ("provider", "sub", "email", "name", "picture")}}


# --- OAuth consent for MCP clients (the authorization endpoint hands the browser here) ---------------------------

def _consent_csrf(request: Request, req: str, user: dict) -> str:
    key = _cfg(request).session_secret.encode()
    return hmac.new(key, f"consent|{user['provider']}|{user['sub']}|{req}".encode(), hashlib.sha256).hexdigest()


def _load_authreq(request: Request, req: str) -> dict | None:
    return request.app.state.signer.load("authreq", req)


@router.get("/auth/consent")
def consent_page(request: Request, req: str):
    user = identity.request_user(request)
    if not user:
        return RedirectResponse("/auth/login?next=" + quote("/auth/consent?req=" + req, safe=""), status_code=302)
    ar = _load_authreq(request, req)
    if not ar:
        return page("Request expired", "<p>This authorization request is invalid or expired. Start again from your client.</p>", 400)
    client = request.app.state.oauth.client_sync(ar["client_id"])
    cname = html.escape((client.client_name if client and client.client_name else ar["client_id"]))
    host = html.escape(urlsplit(ar["redirect_uri"]).netloc or urlsplit(ar["redirect_uri"]).scheme + ":")
    items = "".join(f"<li><code>{html.escape(s)}</code>: {html.escape(SCOPE_HELP.get(s, s))}</li>" for s in ar["scopes"])
    form = (f"<form method=post action='/auth/consent'><input type=hidden name=req value='{html.escape(req)}'>"
            f"<input type=hidden name=csrf value='{_consent_csrf(request, req, user)}'>"
            "<button name=decision value=approve>Approve</button><button name=decision value=deny>Deny</button></form>")
    return page("Authorize application",
                f"<p><b>{cname}</b> (redirects to <code>{host}</code>) wants to access uckslice as "
                f"<b>{html.escape(user.get('email') or user['sub'])}</b> with:</p><ul>{items}</ul>{form}")


@router.post("/auth/consent")
def consent_submit(request: Request, req: str = Form(...), csrf: str = Form(...), decision: str = Form(...)):
    cfg = _cfg(request)
    user = identity.request_user(request)
    if not user:
        return page("Not signed in", "<p>Sign in first.</p>", 401)
    origin = request.headers.get("origin")
    if origin and origin != cfg.origin or not hmac.compare_digest(csrf, _consent_csrf(request, req, user)):
        return page("Forbidden", "<p>Invalid request.</p>", 403)
    ar = _load_authreq(request, req)
    if not ar:
        return page("Request expired", "<p>This authorization request is invalid or expired.</p>", 400)
    if decision != "approve":
        return RedirectResponse(_redirect(ar, error="access_denied"), status_code=303)
    code = request.app.state.oauth.issue_code(ar, user)
    return RedirectResponse(_redirect(ar, code=code), status_code=303)


def _redirect(ar: dict, **params) -> str:
    if ar.get("state"):
        params["state"] = ar["state"]
    u = urlsplit(ar["redirect_uri"])
    q = parse_qsl(u.query) + list(params.items())
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(q), ""))
