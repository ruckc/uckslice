import base64
import hashlib
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import PUBLIC_URL, make_auth_config, session_cookie
from tests.fake_idp import FakeIdP
from uckslice.auth import AuthConfig, AuthConfigError
from uckslice.main import create_app

XRW = {"X-Requested-With": "uckslice"}
MCP_HDRS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def idp():
    return FakeIdP()


@pytest.fixture
def anon(settings, idp):
    """Unauthenticated client against the app wired to the fake IdP."""
    app = create_app(settings, auth_config=make_auth_config(httpx.ASGITransport(app=idp.app)))
    with TestClient(app, anon=True) as c:
        yield c


def login(c, idp, nonce=None, claims=None, state=None, next_="/jobs", **over):
    r = c.get(f"/auth/login?provider=fake&next={next_}", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    cl = claims or idp.id_claims(nonce or q["nonce"][0], **over)
    code = idp.issue_code(q["code_challenge"][0], cl)
    return c.get(f"/auth/fake/callback?code={code}&state={state or q['state'][0]}", follow_redirects=False)


def logged_in(c, idp):
    assert login(c, idp).status_code == 302
    c.headers.update(XRW)
    return c


# ---- startup ---------------------------------------------------------------------------------------------------
def test_refuses_to_start_unconfigured(settings):
    with pytest.raises(AuthConfigError) as e:
        create_app(settings, auth_config=AuthConfig())
    for name in ("UCKSLICE_PUBLIC_URL", "UCKSLICE_SESSION_SECRET", "UCKSLICE_OIDC_PROVIDERS"):
        assert name in str(e.value)


def test_google_defaults_from_env():
    cfg = AuthConfig.from_env({"UCKSLICE_PUBLIC_URL": "https://s.example.com", "UCKSLICE_SESSION_SECRET": "x" * 40,
                               "UCKSLICE_OIDC_PROVIDERS": "google", "UCKSLICE_OIDC_GOOGLE_CLIENT_ID": "id",
                               "UCKSLICE_OIDC_GOOGLE_CLIENT_SECRET": "s",
                               "UCKSLICE_OIDC_GOOGLE_ALLOWED_EMAILS": "A@x.com", "UCKSLICE_OIDC_GOOGLE_ALLOWED_DOMAINS": "x.com"})
    g = cfg.provider("google")
    assert cfg.callback_url("google") == "https://s.example.com/auth/google/callback"
    assert g.issuer == "https://accounts.google.com" and cfg.problems() == []
    assert g.allows({"email": "a@x.com", "email_verified": True})
    assert not g.allows({"email": "a@x.com", "email_verified": False})  # unverified email never matches
    assert g.allows({"hd": "x.com", "email": "z@x.com", "email_verified": True})
    assert not g.allows({"email": "b@y.com", "email_verified": True})


# ---- login flow ------------------------------------------------------------------------------------------------
def test_login_redirect_contents(anon, idp):
    r = anon.get("/auth/login?provider=fake&next=/jobs", follow_redirects=False)
    assert r.status_code == 302
    u = urlsplit(r.headers["location"])
    q = parse_qs(u.query)
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://idp.test/authorize"
    assert q["response_type"] == ["code"] and q["client_id"] == ["uck-client"]
    assert q["redirect_uri"] == [PUBLIC_URL + "/auth/fake/callback"]
    assert q["code_challenge_method"] == ["S256"] and len(q["code_challenge"][0]) == 43
    assert q["state"][0] and q["nonce"][0] and "openid" in q["scope"][0]
    ck = r.headers["set-cookie"].lower()
    assert "httponly" in ck and "secure" in ck and "samesite=lax" in ck


def test_login_provider_picker_and_open_redirect(settings, idp):
    cfg = make_auth_config(httpx.ASGITransport(app=idp.app))
    from uckslice.auth.config import Provider
    cfg.providers.append(Provider(id="other", label="Other IdP", issuer="https://idp.test", client_id="x"))
    with TestClient(create_app(settings, auth_config=cfg), anon=True) as c:
        page = c.get("/auth/login").text
        assert "Sign in with Fake" in page and "Sign in with Other IdP" in page
        r = login(c, idp, next_="//evil.example")
        assert r.headers["location"] == "/"


def test_callback_success(anon, idp):
    r = login(anon, idp)
    assert r.status_code == 302 and r.headers["location"] == "/jobs"
    sc = [v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("uckslice_session")][0].lower()
    assert "httponly" in sc and "secure" in sc and "samesite=lax" in sc
    me = anon.get("/auth/me").json()
    assert me["user"]["email"] == "alice@example.com" and me["user"]["provider"] == "fake"
    row = anon.app.state.db.one("SELECT * FROM users WHERE provider='fake' AND sub='sub-123'")
    assert row["email"] == "alice@example.com" and row["picture"]


@pytest.mark.parametrize("over", [
    {"aud": "someone-else"}, {"iss": "https://evil.test"}, {"exp": int(time.time()) - 600},
    {"nonce": "wrong"}, {"email_verified": False}, {"email": "mallory@example.com"}, {"sub": None},
])
def test_callback_rejects_bad_tokens(anon, idp, over):
    r = login(anon, idp, **over)
    assert r.status_code in (400, 403)
    assert anon.get("/auth/me").status_code == 401


def test_callback_rejects_bad_signature_and_state(anon, idp):
    from tests.fake_idp import _kp
    r = anon.get("/auth/login?provider=fake", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    forged = idp.sign(idp.id_claims(q["nonce"][0]), key=_kp())
    code = idp.issue_code(q["code_challenge"][0], idp.id_claims(q["nonce"][0]))
    idp.codes[code]["claims"] = idp.id_claims(q["nonce"][0])
    orig = idp.sign
    idp.sign = lambda claims, key=None, kid=None: forged
    try:
        assert anon.get(f"/auth/fake/callback?code={code}&state={q['state'][0]}", follow_redirects=False).status_code == 400
    finally:
        idp.sign = orig
    assert login(anon, idp, state="bogus").status_code == 400  # state mismatch
    assert anon.get("/auth/fake/callback?code=x&state=y").status_code == 400  # no flow cookie at all


def test_allowlist_deny_by_default(anon, idp):
    assert login(anon, idp, email="mallory@example.com").status_code == 403
    assert anon.app.state.db.one("SELECT * FROM users WHERE email='mallory@example.com'") is None


def test_logout_needs_csrf_header(anon, idp):
    login(anon, idp)
    assert anon.post("/auth/logout").status_code == 403
    assert anon.post("/auth/logout", headers=XRW).status_code == 200
    assert anon.get("/auth/me").status_code == 401


# ---- gate / CSRF -----------------------------------------------------------------------------------------------
def test_unauthenticated_api_is_401_and_public_paths_open(anon):
    for p in ("/api/printers", "/api/jobs", "/api/mcp/clients", "/api/push/events", "/openapi.json", "/docs",
              "/api/cameras", "/api/cameras/ender5-cam/snapshot", "/api/cameras/ender5-cam/stream",
              "/api/firmware", "/api/firmware/ender5-skr-mini-e3-v3/firmware.bin"):
        assert anon.get(p).status_code == 401, p
    r = anon.get("/api/printers", headers={"Accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/auth/login?next=")
    assert anon.get("/api/health").json() == {"status": "ok"}
    assert anon.get("/auth/providers").status_code == 200
    assert anon.get("/.well-known/oauth-protected-resource/mcp").status_code == 200
    assert anon.get("/.well-known/oauth-authorization-server").status_code == 200
    assert anon.get("/auth/me").status_code == 401  # reachable, but says "not logged in"


def test_csrf_and_origin(anon, idp):
    login(anon, idp)  # cookie only: no X-Requested-With default
    assert anon.get("/api/printers").status_code == 200  # GET needs no header
    url = "/api/operator-requests/999/resolve"  # any cookie-authenticated write
    assert anon.post(url).status_code == 403
    assert anon.post(url, headers={**XRW, "Origin": "https://evil.example"}).status_code == 403
    assert anon.post(url, headers={**XRW, "Origin": PUBLIC_URL}).status_code == 204
    assert anon.post(url, headers=XRW).status_code == 204


def test_push_subscription_records_user(anon, idp):
    logged_in(anon, idp)
    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "AAAA", "auth": "BBBB"}}
    assert anon.post("/api/push/subscribe", json={"subscription": sub}).status_code == 200
    row = anon.app.state.db.one("SELECT * FROM push_sub_users WHERE endpoint=?", (sub["endpoint"],))
    assert row["email"] == "alice@example.com" and row["sub"] == "sub-123"


# ---- MCP -------------------------------------------------------------------------------------------------------
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


def mcp_session(c, token):
    h = {**MCP_HDRS, "Authorization": f"Bearer {token}"}
    r = c.post("/mcp", json=INIT, headers=h)
    assert r.status_code == 200, r.text
    h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
    c.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=h)
    return h


def tool(c, h, name, args, i=2):
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": i, "method": "tools/call",
                             "params": {"name": name, "arguments": args}}, headers=h)
    data = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")] or [r.json()]
    return data[0]["result"]


def test_mcp_401_challenge_and_metadata(anon):
    r = anon.post("/mcp", json=INIT, headers=MCP_HDRS)
    assert r.status_code == 401
    assert f'resource_metadata="{PUBLIC_URL}/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]
    for path in ("/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"):
        d = anon.get(path).json()
        assert d["resource"] == PUBLIC_URL + "/mcp" and d["authorization_servers"] == [PUBLIC_URL + "/"] or \
            d["authorization_servers"] == [PUBLIC_URL]
        assert set(d["scopes_supported"]) == {"uckslice.read", "uckslice.slice", "uckslice.print"}
    md = anon.get("/.well-known/oauth-authorization-server").json()
    assert md["code_challenge_methods_supported"] == ["S256"] and "registration_endpoint" not in md \
        and md["client_id_metadata_document_supported"] is True
    assert md["token_endpoint"].endswith("/token") and md["revocation_endpoint"].endswith("/revoke")
    assert md["token_endpoint_auth_methods_supported"] == ["none"]


def test_static_tokens_are_gone(anon, idp):
    logged_in(anon, idp)
    assert anon.post("/api/tokens", json={"name": "full"}).status_code == 404
    anon.cookies.clear()
    assert anon.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": "Bearer uck_x"}).status_code == 401


# ---- OAuth authorization server --------------------------------------------------------------------------------
def pkce():
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def register(c, redirect="http://localhost:9999/cb", **kw):
    """Stand-in for a CIMD client: validate like the real fetch does, then seed the provider's metadata cache."""
    import time, types
    from uckslice.auth import oauth as o
    prov = c.app.state.oauth
    cid = f"https://client.example/{secrets.token_hex(4)}/client.json"
    try:
        o.check_redirect_uri(redirect)
        if set(kw.get("scope", "").split()) - set(o.ALL_SCOPES):
            raise ValueError("scope")
    except Exception:  # noqa: BLE001
        return types.SimpleNamespace(status_code=400, json=lambda: {})
    prov._cimd[cid] = (time.time() + 600, o.CIMDClient(
        client_id=cid, client_name="Test MCP Client", redirect_uris=[redirect], token_endpoint_auth_method="none",
        grant_types=["authorization_code", "refresh_token"], response_types=["code"],
        scope=kw.get("scope") or " ".join(o.ALL_SCOPES)))
    return types.SimpleNamespace(status_code=201, json=lambda: {"client_id": cid})


def authorize(c, idp, cid, challenge, scope="uckslice.read uckslice.slice uckslice.print", redirect="http://localhost:9999/cb",
              approve=True, resource=None):
    q = {"response_type": "code", "client_id": cid, "redirect_uri": redirect, "code_challenge": challenge,
         "code_challenge_method": "S256", "state": "st8", "scope": scope}
    if resource:
        q["resource"] = resource
    r = c.get("/authorize", params=q, follow_redirects=False)
    assert r.status_code == 302, r.text
    loc = r.headers["location"]
    if not loc.startswith(PUBLIC_URL + "/auth/consent"):
        return loc
    if not c.cookies.get("uckslice_session"):
        r2 = c.get(loc.removeprefix(PUBLIC_URL), follow_redirects=False)
        assert r2.headers["location"].startswith("/auth/login?next=")
        assert login(c, idp).status_code == 302
    page = c.get(loc.removeprefix(PUBLIC_URL)).text
    assert "Test MCP Client" in page and scope.split()[0] in page
    req = re.search(r"name=req value='([^']+)'", page).group(1)
    csrf = re.search(r"name=csrf value='([^']+)'", page).group(1)
    r3 = c.post("/auth/consent", data={"req": req, "csrf": csrf, "decision": "approve" if approve else "deny"},
                follow_redirects=False)
    assert r3.status_code == 303
    return r3.headers["location"]


def get_code(c, idp, cid, challenge, **kw):
    loc = authorize(c, idp, cid, challenge, **kw)
    q = parse_qs(urlsplit(loc).query)
    assert q["state"] == ["st8"]
    return q


def token(c, **data):
    return c.post("/token", data=data)


def full_oauth(c, idp, scope="uckslice.read uckslice.slice uckslice.print"):
    cid = register(c).json()["client_id"]
    v, ch = pkce()
    code = get_code(c, idp, cid, ch, scope=scope)["code"][0]
    r = token(c, grant_type="authorization_code", client_id=cid, code=code, code_verifier=v,
              redirect_uri="http://localhost:9999/cb", resource=PUBLIC_URL + "/mcp")
    assert r.status_code == 200, r.text
    return cid, r.json()


def test_dcr_disabled_and_cimd_rules(anon):
    from uckslice.auth import oauth as o
    assert anon.post("/register", json={"redirect_uris": ["https://x.example/cb"]}).status_code in (401, 404, 405)
    assert o.is_cimd_id("https://client.example/id.json") and not o.is_cimd_id("https://client.example")
    assert not o.is_cimd_id("http://client.example/id.json") and not o.is_cimd_id("abc123")
    import asyncio
    prov = anon.app.state.oauth
    for bad in ("https://localhost/c.json", "https://127.0.0.1/c.json", "https://10.0.0.5/c.json"):
        assert asyncio.run(prov.get_client(bad)) is None, bad


def test_redirect_validation(anon):
    r = register(anon)
    assert r.status_code == 201 and r.json()["client_id"]
    for bad in ("http://evil.example/cb", "javascript:alert(1)", "https://x.example/cb#frag"):
        assert register(anon, redirect=bad).status_code == 400, bad
    assert register(anon, redirect="https://client.example/cb").status_code == 201
    assert register(anon, redirect="cursor://anysphere.cursor/cb").status_code == 201
    assert register(anon, scope="uckslice.read root").status_code == 400


def test_oauth_end_to_end_with_scopes(anon, idp):
    cid, tok = full_oauth(anon, idp)
    assert tok["access_token"].startswith("uckat_") and tok["refresh_token"].startswith("uckrt_")
    assert set(tok["scope"].split()) == {"uckslice.read", "uckslice.slice", "uckslice.print"}
    anon.cookies.clear()
    h = mcp_session(anon, tok["access_token"])
    assert not tool(anon, h, "list_printers", {}).get("isError")
    # a read-only grant
    _, ro = full_oauth(anon, idp, scope="uckslice.read")
    hr = mcp_session(anon, ro["access_token"])
    res = tool(anon, hr, "start_print", {"printer": "ender5", "job_id": 1, "confirm": True})
    assert res["isError"] and "insufficient_scope" in res["content"][0]["text"]
    # operator requests record the OAuth user
    res = tool(anon, h, "request_operator_action", {"printer": "ender5", "action": "clear_bed", "message": "pls"})
    assert not res.get("isError")
    row = anon.app.state.db.one("SELECT * FROM operator_request_users")
    assert row["email"] == "alice@example.com"


def test_loopback_redirect_any_port(anon, idp):
    """Native clients (Claude Code) list http://localhost/callback and listen on a free port (RFC 8252 7.3)."""
    cid = register(anon, redirect="http://localhost/callback").json()["client_id"]
    v, ch = pkce()
    code = get_code(anon, idp, cid, ch, redirect="http://localhost:53682/callback")["code"][0]
    r = token(anon, grant_type="authorization_code", client_id=cid, code=code, code_verifier=v,
              redirect_uri="http://localhost:53682/callback", resource=PUBLIC_URL + "/mcp")
    assert r.status_code == 200, r.text
    q = {"response_type": "code", "client_id": cid, "code_challenge": ch, "code_challenge_method": "S256",
         "state": "s"}
    for bad in ("http://localhost:53682/other", "http://127.0.0.1:53682/callback", "https://localhost:53682/callback",
                "http://evil.example:53682/callback"):
        assert anon.get("/authorize", params={**q, "redirect_uri": bad}, follow_redirects=False).status_code == 400, bad


def test_connected_apps(anon, idp):
    cid, tok = full_oauth(anon, idp)
    anon.headers.update(XRW)
    apps = anon.get("/api/mcp/clients").json()
    assert len(apps) == 1 and apps[0]["client_name"] == "Test MCP Client" and apps[0]["active"]
    assert set(apps[0]) >= {"id", "client_id", "scopes", "connected_at", "last_used_at"} and "family" not in apps[0]
    assert anon.get("/api/mcp/server").json()["url"] == PUBLIC_URL + "/mcp"
    assert anon.delete("/api/mcp/clients/nope").status_code == 404
    assert anon.delete(f"/api/mcp/clients/{apps[0]['id']}").status_code == 204
    assert anon.get("/api/mcp/clients").json()[0]["active"] is False
    anon.cookies.clear()
    assert anon.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": f"Bearer {tok['access_token']}"}).status_code == 401
    assert token(anon, grant_type="refresh_token", client_id=cid, refresh_token=tok["refresh_token"]).status_code == 400


def test_consent_denied(anon, idp):
    cid = register(anon).json()["client_id"]
    _, ch = pkce()
    login(anon, idp)
    loc = authorize(anon, idp, cid, ch, approve=False)
    assert "error=access_denied" in loc and "code=" not in loc


def test_pkce_failure_and_code_single_use(anon, idp):
    cid = register(anon).json()["client_id"]
    v, ch = pkce()
    code = get_code(anon, idp, cid, ch)["code"][0]
    bad = token(anon, grant_type="authorization_code", client_id=cid, code=code, code_verifier=pkce()[0],
                redirect_uri="http://localhost:9999/cb")
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_grant"
    ok = token(anon, grant_type="authorization_code", client_id=cid, code=code, code_verifier=v,
               redirect_uri="http://localhost:9999/cb")
    assert ok.status_code == 200
    replay = token(anon, grant_type="authorization_code", client_id=cid, code=code, code_verifier=v,
                   redirect_uri="http://localhost:9999/cb")
    assert replay.status_code == 400
    # replay revokes what the code minted
    anon.cookies.clear()
    assert anon.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": f"Bearer {ok.json()['access_token']}"}).status_code == 401


def test_authorize_rejects_plain_pkce_redirect_mismatch_and_resource(anon, idp):
    cid = register(anon).json()["client_id"]
    _, ch = pkce()
    base = {"response_type": "code", "client_id": cid, "redirect_uri": "http://localhost:9999/cb",
            "code_challenge": ch, "state": "s"}
    r = anon.get("/authorize", params={**base, "code_challenge_method": "plain"}, follow_redirects=False)
    assert "consent" not in r.headers.get("location", "") and r.status_code in (302, 400)
    r = anon.get("/authorize", params={**base, "code_challenge_method": "S256", "redirect_uri": "http://localhost:9999/other"},
                 follow_redirects=False)
    assert r.status_code == 400  # never redirect to an unregistered URI
    r = anon.get("/authorize", params={**base, "code_challenge_method": "S256", "resource": "https://other.example/mcp"},
                 follow_redirects=False)
    assert "error=invalid_target" in r.headers["location"]


def test_token_redirect_mismatch(anon, idp):
    cid = register(anon).json()["client_id"]
    v, ch = pkce()
    code = get_code(anon, idp, cid, ch)["code"][0]
    r = token(anon, grant_type="authorization_code", client_id=cid, code=code, code_verifier=v,
              redirect_uri="http://localhost:9999/evil")
    assert r.status_code == 400


def test_refresh_rotation_and_reuse_detection(anon, idp):
    cid, tok = full_oauth(anon, idp)
    r1 = token(anon, grant_type="refresh_token", client_id=cid, refresh_token=tok["refresh_token"])
    assert r1.status_code == 200
    new = r1.json()
    assert new["refresh_token"] != tok["refresh_token"] and new["access_token"] != tok["access_token"]
    r2 = token(anon, grant_type="refresh_token", client_id=cid, refresh_token=tok["refresh_token"])  # reuse
    assert r2.status_code == 400
    r3 = token(anon, grant_type="refresh_token", client_id=cid, refresh_token=new["refresh_token"])  # family dead
    assert r3.status_code == 400
    anon.cookies.clear()
    assert anon.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": f"Bearer {new['access_token']}"}).status_code == 401
    # refresh may not widen scope
    cid, ro = full_oauth(anon, idp, scope="uckslice.read")
    assert token(anon, grant_type="refresh_token", client_id=cid, refresh_token=ro["refresh_token"],
                 scope="uckslice.print").status_code == 400


def test_revocation(anon, idp):
    cid, tok = full_oauth(anon, idp)
    assert anon.post("/revoke", data={"token": tok["refresh_token"], "client_id": cid}).status_code == 200
    anon.cookies.clear()
    assert anon.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": f"Bearer {tok['access_token']}"}).status_code == 401
    assert token(anon, grant_type="refresh_token", client_id=cid, refresh_token=tok["refresh_token"]).status_code == 400


def test_expired_access_token_rejected(anon, idp):
    _, tok = full_oauth(anon, idp)
    anon.app.state.db.execute("UPDATE oauth_tokens SET expires_at=1 WHERE kind='access'")
    anon.cookies.clear()
    assert anon.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": f"Bearer {tok['access_token']}"}).status_code == 401


# ---- opt-in upstream JWT trust ---------------------------------------------------------------------------------
def upstream_token(idp, aud, **over):
    now = int(time.time())
    return idp.sign({"iss": idp.issuer, "sub": "s1", "aud": aud, "exp": now + 300, "iat": now,
                     "email": "alice@example.com", "email_verified": True, "scope": "uckslice.read", **over})


def test_upstream_jwt_off_by_default(anon, idp):
    t = upstream_token(idp, PUBLIC_URL + "/mcp")
    assert anon.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": f"Bearer {t}"}).status_code == 401


def test_upstream_jwt_when_trusted(settings, idp):
    cfg = make_auth_config(httpx.ASGITransport(app=idp.app), trust_upstream=True)
    with TestClient(create_app(settings, auth_config=cfg), anon=True) as c:
        ok = upstream_token(idp, PUBLIC_URL + "/mcp")
        h = mcp_session(c, ok)
        assert not tool(c, h, "list_printers", {}).get("isError")
        assert tool(c, h, "start_print", {"printer": "ender5", "job_id": 1, "confirm": True})["isError"]
        for bad in (upstream_token(idp, "https://other/mcp"), upstream_token(idp, PUBLIC_URL + "/mcp", exp=1),
                    upstream_token(idp, PUBLIC_URL + "/mcp", iss="https://evil.test"),
                    upstream_token(idp, PUBLIC_URL + "/mcp", email="mallory@example.com")):
            assert c.post("/mcp", json=INIT, headers={**MCP_HDRS, "Authorization": f"Bearer {bad}"}).status_code == 401


# ---- auth.ruck.io: ServiceAccount client assertion, RFC 9207 iss, allowed subs -----------------------------------
def test_client_assertion_from_file_reread_each_time(settings, idp, tmp_path):
    tokfile = tmp_path / "token"
    tokfile.write_text("sa-token-1\n")
    cfg = make_auth_config(httpx.ASGITransport(app=idp.app))
    cfg.providers[0].client_secret = None
    cfg.providers[0].client_assertion_file = str(tokfile)
    with TestClient(create_app(settings, auth_config=cfg), anon=True) as c:
        assert login(c, idp).status_code == 302
        tokfile.write_text("sa-token-2\n")  # the kubelet rotated it
        assert login(c, idp).status_code == 302
    first, second = idp.token_requests
    assert first["client_assertion"] == "sa-token-1" and second["client_assertion"] == "sa-token-2"
    assert first["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    assert first["client_id"] == "uck-client" and first["basic"] is None


def test_client_assertion_file_missing_fails_closed(settings, idp, tmp_path):
    cfg = make_auth_config(httpx.ASGITransport(app=idp.app))
    cfg.providers[0].client_assertion_file = str(tmp_path / "nope")
    with TestClient(create_app(settings, auth_config=cfg), anon=True) as c:
        assert login(c, idp).status_code == 400
        assert c.get("/auth/me").status_code == 401


def _login_iss(c, idp, iss):
    r = c.get("/auth/login?provider=fake&next=/jobs", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    code = idp.issue_code(q["code_challenge"][0], idp.id_claims(q["nonce"][0]))
    extra = f"&iss={iss}" if iss is not None else ""
    return c.get(f"/auth/fake/callback?code={code}&state={q['state'][0]}{extra}", follow_redirects=False)


def test_authorization_response_iss(anon, idp):
    assert _login_iss(anon, idp, "https://evil.test").status_code == 400  # mix-up: another issuer's response
    assert _login_iss(anon, idp, None).status_code == 302  # not advertised: optional
    idp.iss_param = True
    anon.app.state.oidc["fake"]._disc = None  # re-read discovery
    assert _login_iss(anon, idp, None).status_code == 400  # advertised: required
    assert _login_iss(anon, idp, idp.issuer).status_code == 302


def test_allowed_subs(settings, idp):
    cfg = make_auth_config(httpx.ASGITransport(app=idp.app))
    cfg.providers[0].allowed_emails = []
    cfg.providers[0].allowed_subs = ["opaque-42"]
    with TestClient(create_app(settings, auth_config=cfg), anon=True) as c:
        assert login(c, idp, sub="someone-else").status_code == 403
        assert login(c, idp, sub="opaque-42", email=None).status_code == 302


def test_ruckio_from_env():
    cfg = AuthConfig.from_env({"UCKSLICE_PUBLIC_URL": "https://s.example.com", "UCKSLICE_SESSION_SECRET": "x" * 40,
                               "UCKSLICE_OIDC_PROVIDERS": "google,ruckio", "UCKSLICE_OIDC_GOOGLE_CLIENT_ID": "id",
                               "UCKSLICE_OIDC_GOOGLE_CLIENT_SECRET": "s",
                               "UCKSLICE_OIDC_RUCKIO_ISSUER": "https://auth.ruck.io",
                               "UCKSLICE_OIDC_RUCKIO_CLIENT_ID": "rio_x",
                               "UCKSLICE_OIDC_RUCKIO_CLIENT_ASSERTION_FILE": "/var/run/secrets/auth.ruck.io/token",
                               "UCKSLICE_OIDC_RUCKIO_ALLOWED_SUBS": "a, b"})
    r = cfg.provider("ruckio")
    assert r.label == "ruck.io" and r.client_assertion_file.endswith("/token") and r.allowed_subs == ["a", "b"]
    assert cfg.problems() == [] and cfg.callback_url("ruckio") == "https://s.example.com/auth/ruckio/callback"
