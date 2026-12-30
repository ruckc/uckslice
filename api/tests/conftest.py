import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
import httpx
import respx
import psycopg
import yaml
from fastapi.testclient import TestClient

from uckslice.config import Settings
from uckslice.main import create_app

HERE = Path(__file__).parent
UCKPRINT = "http://uckprint.test/print/api/v1"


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
                    orca_bin=str(fake_orca), orca_xvfb=False, database_url=database_url,
                    uckprint_url=UCKPRINT, uckprint_token="upk_test", uckprint_events=False,
                    public_url="https://slice.example.test", seed_benchmarks=False)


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


class FakeUckprint:
    """Just enough of uckprint's API v1 (ruckc/uckprint docs/api.md) to test against: printers, readiness, held jobs
    with Idempotency-Key, and the start gate (PATCH hold=false + require_ready)."""

    def __init__(self):
        self.readiness = {p: {"state": "needs_reset", "filament": None, "nozzle": None, "reason": "never confirmed",
                              "confirmed_by": None, "confirmed_at": None} for p in ("ender5", "a350")}
        self.jobs: dict[str, dict] = {}
        self.keys: dict[str, str] = {}
        self.uploads: list[httpx.Request] = []
        self.fail_submit: httpx.Response | None = None
        self.gate = None  # threading.Event: hold POST /jobs until set
        self.printer_override = None  # httpx.Response or exception for GET /printers/{id}
        self.camera_down = False
        self.stream_requests: list[httpx.Request] = []
        self.current = {}  # printer id -> uckprint job id printing now
        self.swap = {}  # printer id -> current_job.filament_swap {color, index, count} (uckprint >= 0.7)
        self.reprints: list = []
        self.controls: list = []
        self.gcodes: list = []
        self.queue_ops: list = []
        self.pstate: dict[str, str] = {}  # printer id -> state (default idle)
        self.fail_patch = None  # a response PATCH /jobs/{id} returns instead
        self.actions: list[tuple[str, dict]] = []
        self.timelapse_macro = False  # firmware.capabilities.timelapse_macro on GET /printers/{id}
        self.timelapse_tar: bytes | None = None  # GET /jobs/{id}/timelapse.tar
        self.timelapse_deleted: list[str] = []

    @staticmethod
    def problem(status, code, detail, blocked=None):
        return httpx.Response(status, headers={"content-type": "application/problem+json"},
                              json={"type": f"https://uckprint/errors/{code}", "title": code, "status": status,
                                    "detail": detail, "code": code, "blocked_reason": blocked})

    def printer(self, request, pid):
        if isinstance(self.printer_override, Exception):
            raise self.printer_override
        if self.printer_override is not None:
            return self.printer_override
        if pid not in self.readiness:
            return self.problem(404, "not_found", f"no printer {pid}")
        return httpx.Response(200, json={
            "id": pid, "name": pid, "connection": "connected", "state": self.pstate.get(pid, "idle"), "error": None,
            "heaters": {"tool0": {"actual": 21.0, "target": 0.0}, "bed": {"actual": 20.0, "target": 0.0}},
            "readiness": self.readiness[pid], "current_job": None,
            "queue": {"paused": False,
                      "length": sum(1 for j in self.jobs.values() if j["printer"] == pid and j["state"] == "queued")},
            "camera_ids": [], **({"current_job": {"id": self.current[pid], "filament_swap": self.swap.get(pid)}}
                                  if pid in self.current else {}),
            **({"firmware": {"capabilities": {"timelapse_macro": True}}} if self.timelapse_macro else {})})

    def get_readiness(self, request, pid):
        return httpx.Response(200, json=self.readiness[pid])

    def put_readiness(self, request, pid):
        b = json.loads(request.content)
        r = self.readiness[pid]
        if b["state"] == "ready":
            r.update(state="ready", filament=b.get("filament"), nozzle=b.get("nozzle"), tool=b.get("tool", "fdm"),
                     bit=b.get("bit"), reason=None,
                     confirmed_by=request.headers.get("x-uckprint-actor"), confirmed_at="2026-12-22T12:00:00Z")
        else:
            r.update(state="needs_reset", reason=b.get("reason"))
        return httpx.Response(200, json=r)

    def submit(self, request):
        if self.gate is not None:
            self.gate.wait(10)
        self.uploads.append(request)
        if self.fail_submit is not None:
            return self.fail_submit
        key = request.headers.get("idempotency-key")
        if key in self.keys:
            return httpx.Response(200, json=self.jobs[self.keys[key]])
        body = request.content
        spec = json.loads(body.split(b'name="job"', 1)[1].split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0])
        jid = f"j_{len(self.jobs) + 1}"
        self.jobs[jid] = {"id": jid, "printer": spec["printer"], "name": spec.get("name", "x"),
                          "state": "held" if spec.get("hold") else "queued", "position": 0,
                          "requirements": spec["requirements"], "source": spec.get("source"), "spec": spec,
                          "actor": request.headers.get("x-uckprint-actor")}
        self.keys[key] = jid
        return httpx.Response(201, json=self.jobs[jid])

    def timelapse_get(self, request, jid):
        if self.timelapse_tar is None:
            return self.problem(404, "not_found", "no timelapse")
        return httpx.Response(200, content=self.timelapse_tar, headers={"content-type": "application/x-tar"})

    def timelapse_delete(self, request, jid):
        self.timelapse_deleted.append(jid)
        return httpx.Response(204)

    def list_jobs(self, request):
        system = request.url.params.get("source_system")
        q = request.url.params
        jobs = [j for j in self.jobs.values() if (not system or (j.get("source") or {}).get("system") == system)
                and (not q.get("printer") or j["printer"] == q["printer"]) and (not q.get("state") or j["state"] in q["state"].split(","))]
        return httpx.Response(200, json={"jobs": jobs, "next_cursor": None})

    def get_job(self, request, jid):
        return httpx.Response(200, json=self.jobs[jid]) if jid in self.jobs else self.problem(404, "not_found", jid)

    def patch_job(self, request, jid):
        j = self.jobs.get(jid)
        if not j:
            return self.problem(404, "not_found", jid)
        if self.fail_patch is not None:
            return self.fail_patch
        b = json.loads(request.content)
        if j["state"] not in ("held", "queued"):
            return self.problem(409, "conflict", f"the job is {j['state']}; only held or queued jobs can change")
        if b.get("hold") is False:
            r, req = self.readiness[j["printer"]], j["requirements"]
            if b.get("require_ready"):
                if r["state"] != "ready":
                    return self.problem(409, "printer_not_ready", f"{j['printer']} is needs_reset", "needs_reset")
                if r["filament"] != req["filament"]:
                    return self.problem(409, "requirements_mismatch",
                                        f"job needs {req['filament']}, {r['filament']} loaded", "filament_mismatch")
                if r["nozzle"] != req["nozzle"]:
                    return self.problem(409, "requirements_mismatch",
                                        f"job needs {req['nozzle']}, {r['nozzle']} fitted", "nozzle_mismatch")
            j["state"] = "printing"
            r.update(state="needs_reset", reason=f"job {jid} started")
        return httpx.Response(200, json=j)

    def reprint(self, request, jid):
        src = self.jobs.get(jid)
        if not src:
            return self.problem(404, "not_found", jid)
        b = json.loads(request.content or b"{}")
        r, req = self.readiness[src["printer"]], src["requirements"]
        if b.get("require_ready") and r["state"] != "ready":
            return self.problem(409, "printer_not_ready", f"{src['printer']} is needs_reset", "needs_reset")
        nid = f"j_{len(self.jobs) + 1}"
        self.jobs[nid] = {**src, "id": nid, "state": "held" if b.get("hold") else "printing", "error": None,
                          "reprint_of": jid}
        self.reprints.append((jid, b))
        if not b.get("hold"):
            r.update(state="needs_reset", reason=f"job {nid} started")
        return httpx.Response(201, json=self.jobs[nid])

    def printer_action(self, request, pid):
        b = json.loads(request.content)
        self.controls.append((pid, b))
        if b["action"] in ("home", "move", "extrude", "motors_off") and self.pstate.get(pid) in ("printing", "paused"):
            return self.problem(409, "printer_busy", f"{pid} is printing")
        return httpx.Response(202, json={"accepted": True})

    def gcode(self, request, pid):
        self.gcodes.append((pid, json.loads(request.content)))
        return httpx.Response(202, json={"accepted": True})

    def queue_op(self, request, pid, op):
        self.queue_ops.append((pid, op))
        return httpx.Response(202, json={"paused": op == "pause"})

    def job_action(self, request, jid):
        if jid not in self.jobs:
            return self.problem(404, "not_found", jid)
        b = json.loads(request.content)
        self.actions.append((jid, b))
        if b.get("action") == "cancel":
            self.jobs[jid]["state"] = "cancelled"
        return httpx.Response(200, json=self.jobs[jid])

    def install(self, router):
        b = UCKPRINT
        router.post(url__regex=rf"^{b}/jobs/(?P<jid>[^/]+)/actions$").mock(side_effect=self.job_action)
        router.post(url__regex=rf"^{b}/jobs/(?P<jid>[^/]+)/reprint$").mock(side_effect=self.reprint)
        router.post(url__regex=rf"^{b}/printers/(?P<pid>[^/]+)/actions$").mock(side_effect=self.printer_action)
        router.post(url__regex=rf"^{b}/printers/(?P<pid>[^/]+)/gcode$").mock(side_effect=self.gcode)
        router.post(url__regex=rf"^{b}/printers/(?P<pid>[^/]+)/queue/(?P<op>pause|resume)$").mock(side_effect=self.queue_op)
        router.get(url__regex=rf"^{b}/printers/(?P<pid>[^/]+)$").mock(side_effect=self.printer)
        router.get(url__regex=rf"^{b}/printers/(?P<pid>[^/]+)/readiness$").mock(side_effect=self.get_readiness)
        router.put(url__regex=rf"^{b}/printers/(?P<pid>[^/]+)/readiness$").mock(side_effect=self.put_readiness)
        router.get(f"{b}/jobs").mock(side_effect=self.list_jobs)
        router.post(f"{b}/jobs").mock(side_effect=self.submit)
        router.get(url__regex=rf"^{b}/jobs/(?P<jid>[^/]+)$").mock(side_effect=self.get_job)
        router.get(url__regex=rf"^{b}/jobs/(?P<jid>[^/]+)/timelapse\.tar$").mock(side_effect=self.timelapse_get)
        router.delete(url__regex=rf"^{b}/jobs/(?P<jid>[^/]+)/timelapse$").mock(side_effect=self.timelapse_delete)
        router.patch(url__regex=rf"^{b}/jobs/(?P<jid>[^/]+)$").mock(side_effect=self.patch_job)
        router.get(f"{b}/cameras").mock(side_effect=self.cameras)
        router.get(f"{b}/firmware").mock(side_effect=self.firmware)
        router.get(url__regex=rf"^{b}/firmware/(?P<name>[^/]+)/(?P<file>[^/]+)$").mock(side_effect=self.firmware_file)
        router.get(url__regex=rf"^{b}/cameras/(?P<cid>[^/]+)/snapshot$").mock(side_effect=self.snapshot)
        router.get(url__regex=rf"^{b}/cameras/(?P<cid>[^/]+)/stream(\?.*)?$").mock(side_effect=self.stream)

    CAMERAS = [{"id": "ender5-cam", "name": "Ender 5", "printer": "ender5", "available": True, "width": 1280,
                "height": 720, "max_fps": 15.0, "rotation": 0, "flip_h": False, "flip_v": False}]
    JPEG = b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9"

    FIRMWARE = [{"name": "ender5-skr-mini-e3-v3", "description": "Ender 5, BTT SKR Mini E3 v3",
                 "klipper_version": "v0.13.0-1", "sha256": "ab12", "size_bytes": 7}]
    FIRMWARE_BIN = b"\x00binary"

    def firmware(self, request):
        return httpx.Response(200, json={"firmware": [{**f, "download_url": "/api/v1/firmware/x/firmware.bin"}
                                                      for f in self.FIRMWARE]})

    def firmware_file(self, request, name, file):
        if name != "ender5-skr-mini-e3-v3" or file not in ("firmware.bin", "firmware.config"):
            return self.problem(404, "not_found", "no firmware")
        if file == "firmware.config":
            return httpx.Response(200, text="CONFIG_MACH_STM32=y\n")
        return httpx.Response(200, content=self.FIRMWARE_BIN, headers={"x-sha256": "ab12",
                              "content-disposition": 'attachment; filename="firmware.bin"'})

    def cameras(self, request):
        return httpx.Response(200, json={"cameras": self.CAMERAS})

    def snapshot(self, request, cid):
        if cid != "ender5-cam":
            return self.problem(404, "not_found", "unknown camera")
        if self.camera_down:
            return self.problem(503, "camera_unavailable", "no frame")
        return httpx.Response(200, content=self.JPEG, headers={"content-type": "image/jpeg",
                                                               "x-frame-time": "2026-12-22T12:00:00Z"})

    def stream(self, request, cid):
        if cid != "ender5-cam":
            return self.problem(404, "not_found", "unknown camera")
        self.stream_requests.append(request)
        part = b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n%s\r\n" % (len(self.JPEG), self.JPEG)
        return httpx.Response(200, content=part * 3,
                              headers={"content-type": "multipart/x-mixed-replace; boundary=frame"})


@pytest.fixture
def uckprint():
    fake = FakeUckprint()
    with respx.mock(assert_all_called=False) as router:
        fake.install(router)
        fake.router, fake.base = router, UCKPRINT
        yield fake


@pytest.fixture(autouse=True)
def benchy_stl(tmp_path_factory, monkeypatch):
    """The image bakes in the pinned #3DBenchy STL; tests use a small closed stand-in (a 60 x 31 x 48 box, lifted
    off z=0 to check that it is put down on the bed)."""
    from uckslice import benchmarks as bm
    p = tmp_path_factory.getbasetemp() / "3DBenchy.stl"
    if not p.is_file():
        p.write_bytes(bm.stl(bm.box(10, 20, 5, 70, 51, 53), "benchy stand-in"))
    monkeypatch.setattr(bm, "BENCHY_STL", p)
    return p
