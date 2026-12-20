import json
import time

import httpx
import pytest
import respx

from uckslice.crypto import SecretBox
from uckslice.engine.base import SliceError, SliceRequest
from uckslice.engine.orca import OrcaAdapter
from uckslice.octoprint import upload_gcode
from uckslice.profiles import ProfileError, ProfileStore, deep_merge


def test_profile_merge(settings):
    r = ProfileStore(settings.profiles_dir).resolve("ender5", "0.4", "pla")
    assert r.machine["retract_length"] == ["0.8"] and r.machine["name"] == "ender5"
    assert r.process["layer_height"] == "0.2"
    with pytest.raises(ProfileError):
        ProfileStore(settings.profiles_dir).resolve("ender5", "../x", "pla")
    assert deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"b": 9}}) == {"a": {"b": 9, "c": 2}}


def test_orca_overrides_temp_copy(settings, tmp_path, monkeypatch):
    log = tmp_path / "log.json"
    monkeypatch.setenv("FAKE_ORCA_LOG", str(log))
    prof = ProfileStore(settings.profiles_dir).resolve("ender5", "0.4", "pla")
    model = tmp_path / "m.stl"; model.write_text("x")
    res = OrcaAdapter(settings.orca_bin).slice(SliceRequest(model, tmp_path / "out", prof, {"staggered_perimeters": "1"}))
    assert res.gcode_path.exists()
    rec = json.loads(log.read_text())
    assert any(d.get("staggered_perimeters") == "1" for d in rec["loaded"])
    assert "staggered_perimeters" not in prof.process  # original untouched
    assert not any(a for a in rec["argv"] if "uckslice-prof" in a and __import__("os").path.exists(a))  # temp removed


def test_orca_xvfb_command():
    from pathlib import Path
    c = OrcaAdapter("orca", xvfb=True).build_command(*[Path(x) for x in "abcde"])
    assert c[:2] == ["xvfb-run", "-a"]


def test_orca_failure(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_FAIL", "1")
    prof = ProfileStore(settings.profiles_dir).resolve("ender5", "0.4", "pla")
    with pytest.raises(SliceError):
        OrcaAdapter(settings.orca_bin).slice(SliceRequest(tmp_path / "m.stl", tmp_path / "o", prof))


@respx.mock
def test_octoprint_prefix_and_flags(tmp_path):
    route = respx.post("http://192.168.23.78/a350/api/files/local").mock(
        return_value=httpx.Response(201, json={"done": True}))
    g = tmp_path / "a.gcode"; g.write_text("G28")
    upload_gcode("http://192.168.23.78/a350/", "KEY", g)
    req = route.calls.last.request
    assert req.headers["x-api-key"] == "KEY"
    body = req.content.decode()
    assert 'name="select"\r\n\r\ntrue' in body and 'name="print"\r\n\r\nfalse' in body


def wait_done(client, jid):
    for _ in range(100):
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("timeout")


def make_job(client, **kw):
    data = {"printer": "ender5", "nozzle": "0.4", "filament": "pla", **kw}
    r = client.post("/api/jobs", files={"model": ("cube.stl", b"solid")}, data=data)
    assert r.status_code == 202, r.text
    return r.json()["id"]


def test_endpoints_and_send(client, settings):
    ps = client.get("/api/printers").json()
    assert {p["id"]: p["bed"]["x"] for p in ps} == {"ender5": 230, "a350": 320}
    assert client.get("/api/profiles").json()["filaments"] == ["pla"]
    jid = make_job(client, brick_layers="true")
    assert wait_done(client, jid)["status"] == "done"
    assert client.get("/api/jobs").json()[0]["id"] == jid
    assert client.post(f"/api/jobs/{jid}/send").status_code == 409  # no key yet
    r = client.put("/api/printers/ender5", json={"api_key": "SECRET"})
    assert r.json()["has_api_key"] and "SECRET" not in r.text
    import sqlite3
    raw = sqlite3.connect(settings.data_dir / "uckslice.db").execute("select api_key_enc from printer_cfg").fetchone()[0]
    assert "SECRET" not in raw
    with respx.mock:
        route = respx.post("http://192.168.23.78/ender5/api/files/local").mock(return_value=httpx.Response(201, json={}))
        assert client.post(f"/api/jobs/{jid}/send").json()["sent"] is True
        assert route.calls.last.request.headers["x-api-key"] == "SECRET"


def test_failed_job(client, monkeypatch):
    jid = make_job(client, filament="nope")
    j = wait_done(client, jid)
    assert j["status"] == "failed" and "missing profile" in j["error"]
    assert client.post(f"/api/jobs/{jid}/send").status_code == 409


def test_secretbox_file(tmp_path):
    a = SecretBox(None, tmp_path / "k"); b = SecretBox(None, tmp_path / "k")
    assert b.decrypt(a.encrypt("x")) == "x"


def test_real_profiles_compose_brick():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "profiles"
    store = ProfileStore(root)
    assert "ender5" in store.listing()["printers"]
    off = store.resolve("ender5", "0.4", "pla", False)
    on = store.resolve("ender5", "0.4", "pla", True)
    assert on.process.get("staggered_perimeters") in (True, "1", 1)
    assert not off.process.get("staggered_perimeters")


def test_gcode_log_delete_resend(client, settings):
    jid = make_job(client)
    wait_done(client, jid)
    r = client.get(f"/api/jobs/{jid}/gcode")
    assert r.status_code == 200 and "cube.gcode" in r.headers["content-disposition"] and r.content
    lg = client.get(f"/api/jobs/{jid}/log").json()
    assert lg["id"] == jid and lg["status"] == "done" and isinstance(lg["log"], str)
    # resend to the *other* printer, always select=true print=false
    assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "a350"}).status_code == 409  # no key
    client.put("/api/printers/a350", json={"api_key": "K2"})
    assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "nope"}).status_code == 422
    with respx.mock:
        route = respx.post("http://192.168.23.78/a350/api/files/local").mock(return_value=httpx.Response(201, json={}))
        r = client.post(f"/api/jobs/{jid}/resend", json={"printer": "a350"})
        assert r.status_code == 200 and r.json()["sent"] is True
        body = route.calls.last.request.content.decode()
        assert route.calls.last.request.headers["x-api-key"] == "K2"
        assert 'name="select"\r\n\r\ntrue' in body and 'name="print"\r\n\r\nfalse' in body
        respx.post("http://192.168.23.78/a350/api/files/local").mock(return_value=httpx.Response(500))
        assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "a350"}).status_code == 502
    assert client.delete(f"/api/jobs/{jid}").status_code == 204
    assert not (settings.data_dir / "jobs" / str(jid)).exists()
    for path in ("gcode", "log"):
        assert client.get(f"/api/jobs/{jid}/{path}").status_code == 404
    assert client.get(f"/api/jobs/{jid}").status_code == 404
    assert client.delete(f"/api/jobs/{jid}").status_code == 404


def test_gcode_not_ready_and_resend_failed(client):
    jid = make_job(client, filament="nope")
    wait_done(client, jid)
    assert client.get(f"/api/jobs/{jid}/gcode").status_code == 409
    assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "a350"}).status_code == 409
    assert "missing profile" in client.get(f"/api/jobs/{jid}/log").json()["error"]
    assert client.get("/api/jobs/9999/gcode").status_code == 404
    assert client.delete(f"/api/jobs/{jid}").status_code == 204
