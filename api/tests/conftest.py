import shutil
import sys
from pathlib import Path

import pytest
import httpx
import yaml
from fastapi.testclient import TestClient

from uckslice.config import Settings
from uckslice.main import create_app

HERE = Path(__file__).parent


@pytest.fixture
def fake_orca(tmp_path):
    p = tmp_path / "orca-slicer"
    p.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_orca.py'} \"$@\"\n")
    p.chmod(0o755)
    return p


@pytest.fixture
def settings(tmp_path, fake_orca):
    pf = tmp_path / "printers.yaml"
    shutil.copy(HERE.parent / "config" / "printers.yaml", pf)
    return Settings(data_dir=tmp_path / "data", profiles_dir=HERE / "fixtures" / "profiles", printers_file=pf,
                    orca_bin=str(fake_orca), orca_xvfb=False, secret_key=None, secret_file=tmp_path / "data" / "k")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


# ---- auth is always on: legacy tests get a logged-in session via env config + a pre-signed cookie ----------------
PUBLIC_URL = "https://slicer.example.test"
SESSION_SECRET = "test-session-secret-0123456789-abcdef"
TEST_USER = {"provider": "fake", "sub": "sub-123", "email": "alice@example.com", "name": "Alice", "picture": None}


def make_auth_config(transport=None, **over):
    from uckslice.auth import AuthConfig
    from uckslice.auth.config import Provider
    from tests.fake_idp import ISSUER
    cfg = AuthConfig(public_url=PUBLIC_URL, session_secret=SESSION_SECRET, transport=transport,
                     providers=[Provider(id="fake", label="Fake", issuer=ISSUER, client_id="uck-client",
                                         client_secret="shh", allowed_emails=["alice@example.com"])])
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg


def session_cookie(user=None, ttl=3600):
    from uckslice.auth.session import Signer
    return Signer(SESSION_SECRET).sign("session", user or TEST_USER, ttl)


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    from fastapi.testclient import TestClient as TC
    monkeypatch.setenv("UCKSLICE_PUBLIC_URL", PUBLIC_URL)
    monkeypatch.setenv("UCKSLICE_SESSION_SECRET", SESSION_SECRET)
    monkeypatch.setenv("UCKSLICE_OIDC_PROVIDERS", "fake")
    monkeypatch.setenv("UCKSLICE_OIDC_FAKE_ISSUER", "https://idp.test")
    monkeypatch.setenv("UCKSLICE_OIDC_FAKE_CLIENT_ID", "uck-client")
    monkeypatch.setenv("UCKSLICE_OIDC_FAKE_ALLOWED_EMAILS", "alice@example.com")
    orig = TC.__init__

    def init(self, app, *a, anon=False, **kw):
        kw.setdefault("base_url", PUBLIC_URL)
        orig(self, app, *a, **kw)
        if not anon:
            self.headers["X-Requested-With"] = "uckslice"
            self.cookies.set("uckslice_session", session_cookie(), domain="slicer.example.test")
    monkeypatch.setattr(TC, "__init__", init)
