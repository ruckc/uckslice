import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
import httpx
import psycopg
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


@pytest.fixture(scope="session")
def pg_admin_url():
    """Admin URL of a real Postgres: UCKSLICE_TEST_DATABASE_URL, else a throwaway postgres:19-alpine container."""
    url = os.environ.get("UCKSLICE_TEST_DATABASE_URL")
    if url:
        yield url
        return
    name = f"uckslice-test-pg-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=test",
                    "-p", "127.0.0.1::5432", "postgres:19-alpine"], check=True, capture_output=True)
    try:
        out = subprocess.run(["docker", "port", name, "5432/tcp"], check=True, capture_output=True, text=True).stdout
        port = out.split()[0].rsplit(":", 1)[1]
        url = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
        for _ in range(60):
            try:
                psycopg.connect(url, connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                time.sleep(0.5)
        else:
            raise RuntimeError("test postgres did not become ready")
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.fixture
def database_url(pg_admin_url):
    """A fresh, empty database per test."""
    base, _, _ = pg_admin_url.rpartition("/")
    dbname = "t_" + uuid.uuid4().hex[:12]
    with psycopg.connect(pg_admin_url, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{dbname}"')
    yield f"{base}/{dbname}"
    with psycopg.connect(pg_admin_url, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')


@pytest.fixture
def settings(tmp_path, fake_orca, database_url):
    pf = tmp_path / "printers.yaml"
    shutil.copy(HERE.parent / "config" / "printers.yaml", pf)
    return Settings(data_dir=tmp_path / "data", profiles_dir=HERE / "fixtures" / "profiles", printers_file=pf,
                    orca_bin=str(fake_orca), orca_xvfb=False, secret_key=None, secret_file=tmp_path / "data" / "k", database_url=database_url)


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
