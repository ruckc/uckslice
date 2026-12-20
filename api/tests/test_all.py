import json
import time

import httpx
import pytest
import threading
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


def wait_sent(client, jid):
    for _ in range(100):
        j = client.get(f"/api/jobs/{jid}").json()
        if j["send_status"] in ("sent", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("upload never finished")


def test_send_is_async_and_blocks_duplicates(client):
    jid = make_job(client)
    wait_done(client, jid)
    client.put("/api/printers/ender5", json={"api_key": "K"})
    gate = threading.Event()

    def slow(request):
        gate.wait(10)
        return httpx.Response(201, json={})

    with respx.mock:
        route = respx.post("http://ender5/api/files/local").mock(side_effect=slow)
        t0 = time.monotonic()
        r = client.post(f"/api/jobs/{jid}/send")
        assert r.status_code == 202 and time.monotonic() - t0 < 2
        assert not gate.is_set() and r.json()["send_status"] in ("queued", "sending")
        for _ in range(100):  # worker picks it up
            if client.get(f"/api/jobs/{jid}").json()["send_status"] == "sending":
                break
            time.sleep(0.05)
        j = client.get(f"/api/jobs/{jid}").json()
        assert j["send_status"] == "sending" and j["sent"] is False
        assert client.post(f"/api/jobs/{jid}/send").status_code == 409
        assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "ender5"}).status_code == 409
        assert client.delete(f"/api/jobs/{jid}").status_code == 409
        # slicing is not blocked by the slow upload
        j2 = make_job(client)
        assert wait_done(client, j2)["status"] == "done"
        gate.set()
        j = wait_sent(client, jid)
        assert j["send_status"] == "sent" and j["sent"] is True and j["sent_at"] and route.called


def test_send_requeued_after_restart(client):
    jid = make_job(client)
    wait_done(client, jid)
    client.put("/api/printers/ender5", json={"api_key": "K"})
    db = client.app.state.db
    db.execute("UPDATE jobs SET send_status='sending', send_printer='ender5' WHERE id=?", (jid,))
    client.app.state.sender.stop()
    from uckslice.send_queue import SendQueue
    sq = SendQueue(db, client.app.state.box, client.app.state.printers)
    with respx.mock:
        respx.post("http://ender5/api/files/local").mock(return_value=httpx.Response(201, json={}))
        sq.start()
        try:
            assert wait_sent(client, jid)["send_status"] == "sent"
        finally:
            sq.stop()
    client.app.state.sender = sq  # keep lifespan shutdown happy


def test_printer_public_url_is_optional(settings):
    import yaml
    from fastapi.testclient import TestClient
    from uckslice.main import create_app
    cfg = yaml.safe_load(settings.printers_file.read_text())
    cfg["printers"][0]["public_url"] = "http://192.168.23.78/ender5"
    settings.printers_file.write_text(yaml.safe_dump(cfg))
    with TestClient(create_app(settings)) as c:
        by_id = {p["id"]: p for p in c.get("/api/printers").json()}
    assert by_id["ender5"]["public_url"] == "http://192.168.23.78/ender5"
    assert by_id["ender5"]["public_path"] == "/ender5"
    assert by_id["a350"]["public_url"] is None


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
    import psycopg
    with psycopg.connect(settings.database_url) as raw_conn:
        raw = raw_conn.execute("select api_key_enc from printer_cfg").fetchone()[0]
    assert "SECRET" not in raw
    with respx.mock:
        route = respx.post("http://ender5/api/files/local").mock(return_value=httpx.Response(201, json={}))
        r = client.post(f"/api/jobs/{jid}/send")
        assert r.status_code == 202 and r.json()["send_status"] == "queued"
        assert wait_sent(client, jid)["sent"] is True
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


# --- profile editor (issue #11) ---
@pytest.fixture
def editor_client(settings, tmp_path):
    from pathlib import Path
    from dataclasses import replace
    from fastapi.testclient import TestClient
    from uckslice.main import create_app
    root = Path(__file__).resolve().parents[2] / "profiles"
    s = replace(settings, profiles_dir=root, profiles_override_dir=tmp_path / "ovr")
    with TestClient(create_app(s)) as c:
        c.ovr = tmp_path / "ovr"
        yield c


def test_fragment_list_and_get(editor_client):
    r = editor_client.get("/api/profiles/fragments").json()
    ids = {f["id"] for f in r}
    assert {"base/process", "printers/ender5/machine", "nozzles/0.4/process", "filaments/pla", "overlays/brick_layers",
            "printers/a350/filaments/abs"} <= ids
    g = editor_client.get("/api/profiles/fragments/nozzles/0.4/process").json()
    assert g["modified"] is False and g["content"] == g["default"]


@pytest.mark.parametrize("bad", ["../README", "base/../compose", "base/nope", "etc/passwd", "base/process.json", "nozzles/0.4/%2e%2e/machine"])
def test_fragment_path_safety(editor_client, bad):
    assert editor_client.get(f"/api/profiles/fragments/{bad}").status_code in (400, 404)
    assert editor_client.put(f"/api/profiles/fragments/{bad}", json={"content": {}}).status_code in (400, 404)


def test_put_validates_then_saves_and_revert(editor_client):
    url = "/api/profiles/fragments/nozzles/0.4/process"
    cur = editor_client.get(url).json()["content"]
    assert editor_client.put(url, json={"content": {**cur, "bogus_key": "1"}}).status_code == 422
    too_tall = editor_client.put(url, json={"content": {**cur, "layer_height": "0.4"}})
    assert too_tall.status_code == 422 and any("80%" in e for e in too_tall.json()["detail"]["errors"])
    assert not editor_client.ovr.exists() or not list(editor_client.ovr.rglob("*.json"))
    ok = editor_client.put(url, json={"content": {**cur, "layer_height": "0.24", "initial_layer_print_height": "0.24"}})
    assert ok.status_code == 200 and ok.json()["modified"] is True
    assert (editor_client.ovr / "nozzles/0.4/process.json").exists()
    q = "?printer=ender5&nozzle=0.4&filament=pla"
    v = editor_client.post("/api/profiles/validate-compose" + q).json()
    assert v["ok"] and v["process"]["layer_height"] == "0.24"
    r = editor_client.delete(url).json()
    assert r["modified"] is False and not (editor_client.ovr / "nozzles/0.4/process.json").exists()


def test_validate_compose_status_and_drafts(editor_client):
    v = editor_client.post("/api/profiles/validate-compose?printer=a350&nozzle=0.6&filament=abs&brick=true").json()
    assert v["ok"] and any("UNTESTED" in w for w in v["warnings"]) and v["status"]["machine"]
    assert v["process"]["staggered_perimeters"] == "1"
    cur = editor_client.get("/api/profiles/fragments/nozzles/0.4/process").json()["content"]
    d = editor_client.post("/api/profiles/validate-compose?printer=ender5&nozzle=0.4&filament=pla",
                           json={"drafts": {"nozzles/0.4/process": {**cur, "layer_height": "0.5"}}}).json()
    assert not d["ok"]
    assert editor_client.post("/api/profiles/validate-compose?printer=zz&nozzle=0.4&filament=pla").status_code == 404


def test_slicing_uses_override(editor_client):
    url = "/api/profiles/fragments/nozzles/0.4/process"
    cur = editor_client.get(url).json()["content"]
    editor_client.put(url, json={"content": {**cur, "layer_height": "0.24", "initial_layer_print_height": "0.24"}})
    store = editor_client.app.state.profiles
    assert store.resolve("ender5", "0.4", "pla").process["layer_height"] == "0.24"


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
        route = respx.post("http://a350/api/files/local").mock(return_value=httpx.Response(201, json={}))
        r = client.post(f"/api/jobs/{jid}/resend", json={"printer": "a350"})
        assert r.status_code == 202
        assert wait_sent(client, jid)["sent"] is True
        body = route.calls.last.request.content.decode()
        assert route.calls.last.request.headers["x-api-key"] == "K2"
        assert 'name="select"\r\n\r\ntrue' in body and 'name="print"\r\n\r\nfalse' in body
        respx.post("http://a350/api/files/local").mock(return_value=httpx.Response(500))
        assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "a350"}).status_code == 202
        j = wait_sent(client, jid)
        assert j["send_status"] == "failed" and "500" in j["send_error"] and j["sent"] is False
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


def test_db_wrapper_and_migrations(settings):
    from uckslice.db import DB
    db = DB(settings.database_url)
    db.migrate()  # idempotent
    assert [r["version"] for r in db.all("SELECT version FROM schema_migrations")] == ["0001_initial", "0002_send_status"]
    jid = db.insert("INSERT INTO jobs(printer,status) VALUES(?,'queued') RETURNING id", ("a",))
    row = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
    assert row["sent"] is False and len(row["created_at"]) == 19 and row["finished_at"] is None
    with pytest.raises(RuntimeError):
        with db.transaction() as tx:
            tx.execute("UPDATE jobs SET status='x' WHERE id=?", (jid,))
            raise RuntimeError
    assert db.one("SELECT status FROM jobs WHERE id=?", (jid,))["status"] == "queued"
    db.close()


def test_placeholder_translation():
    from uckslice.db import translate
    assert translate("SELECT * FROM t WHERE a=? AND b='what?' AND c=?") == "SELECT * FROM t WHERE a=%s AND b='what?' AND c=%s"
    assert translate("SELECT 'it''s ?' , x LIKE '100%' || ? -- why?\n") == "SELECT 'it''s ?' , x LIKE '100%%' || %s -- why?\n"
    assert translate('SELECT "a?b", 50 % ?') == 'SELECT "a?b", 50 %% %s'
