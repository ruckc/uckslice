import json
import re
import time

import pytest
import threading

from uckslice.engine.base import SliceError, SliceRequest
from uckslice.engine.orca import OrcaAdapter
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
    assert "--arrange" not in c  # files sliced as uploaded: Orca centers them
    kept = OrcaAdapter("orca").build_command(*[Path(x) for x in "abcde"], keep_position=True)
    assert kept[kept.index("--arrange"):kept.index("--arrange") + 4] == ["--arrange", "0", "--orient", "0"]
    assert kept[-1] == "d"  # the model stays last


def test_orca_failure(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_FAIL", "1")
    prof = ProfileStore(settings.profiles_dir).resolve("ender5", "0.4", "pla")
    with pytest.raises(SliceError):
        OrcaAdapter(settings.orca_bin).slice(SliceRequest(tmp_path / "m.stl", tmp_path / "o", prof))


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


def test_send_is_async_and_blocks_duplicates(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    uckprint.gate = threading.Event()
    t0 = time.monotonic()
    r = client.post(f"/api/jobs/{jid}/send")
    assert r.status_code == 202 and time.monotonic() - t0 < 2
    assert r.json()["send_status"] in ("queued", "sending")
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
    uckprint.gate.set()
    j = wait_sent(client, jid)
    assert j["send_status"] == "sent" and j["sent"] is True and j["sent_at"] and j["uckprint_job_id"] == "j_1"


def test_send_requeued_after_restart_reuses_idempotency_key(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    assert wait_sent_after(client, jid, lambda: client.post(f"/api/jobs/{jid}/send"))["uckprint_job_id"] == "j_1"
    db = client.app.state.db
    # the pod died after uckprint accepted the upload but before we recorded it
    db.execute("UPDATE jobs SET send_status='sending', uckprint_job_id=NULL WHERE id=?", (jid,))
    client.app.state.sender.stop()
    from uckslice.send_queue import SendQueue
    sq = SendQueue(db, client.app.state.uckprint, client.app.state.printers)
    sq.start()
    try:
        assert wait_sent(client, jid)["uckprint_job_id"] == "j_1"  # same key -> same uckprint job, no duplicate
    finally:
        sq.stop()
    client.app.state.sender = sq  # keep lifespan shutdown happy
    assert len(uckprint.jobs) == 1
    keys = [u.headers["idempotency-key"] for u in uckprint.uploads]
    assert len(set(keys)) == 1 and keys[0].startswith(f"uckslice-job-{jid}-")  # the retry reused the key


def wait_sent_after(client, jid, action):
    assert action().status_code == 202
    return wait_sent(client, jid)


def test_printers_listing_has_no_octoprint_fields(client):
    ps = client.get("/api/printers").json()
    assert set(ps[0]) == {"id", "name", "bed", "nozzles", "tools", "laser", "cnc", "last_filament"}
    assert client.put("/api/printers/ender5", json={"api_key": "K"}).status_code == 405


def test_send_without_uckprint_config_is_refused(settings):
    from fastapi.testclient import TestClient
    from uckslice.main import create_app
    settings.uckprint_token = None
    with TestClient(create_app(settings)) as c:
        jid = make_job(c)
        wait_done(c, jid)
        r = c.post(f"/api/jobs/{jid}/send")
        assert r.status_code == 409 and "UCKSLICE_UCKPRINT_TOKEN" in r.text
        s = c.get("/api/printers/ender5/status").json()
        assert s["available"] is False and s["reason"] == "not_configured"


def test_endpoints_and_send(client, settings, uckprint):
    ps = client.get("/api/printers").json()
    assert {p["id"]: p["bed"]["x"] for p in ps} == {"ender5": 230, "a350": 320}
    assert client.get("/api/profiles").json()["filaments"] == ["pla"]
    jid = make_job(client, brick_layers="true")
    assert wait_done(client, jid)["status"] == "done"
    assert client.get("/api/jobs").json()[0]["id"] == jid
    r = client.post(f"/api/jobs/{jid}/send")
    assert r.status_code == 202 and r.json()["send_status"] == "queued"
    j = wait_sent(client, jid)
    assert j["sent"] is True and j["uckprint_job_id"] == "j_1"
    req = uckprint.uploads[-1]
    assert req.headers["authorization"] == "Bearer upk_test"
    assert re.fullmatch(rf"uckslice-job-{jid}-[0-9a-f]{{16}}", req.headers["idempotency-key"])
    spec = uckprint.jobs["j_1"]["spec"]
    assert spec["hold"] is True and spec["printer"] == "ender5"  # never auto-starts
    assert spec["requirements"] == {"nozzle": "0.4", "filament": "pla"}
    assert spec["source"] == {"system": "uckslice", "ref": str(jid), "url": f"https://slice.example.test/jobs/{jid}"}
    assert b'filename="cube.gcode"' in req.content


def test_failed_job(client, monkeypatch):
    jid = make_job(client, filament="nope")
    j = wait_done(client, jid)
    assert j["status"] == "failed" and "missing profile" in j["error"]
    assert client.post(f"/api/jobs/{jid}/send").status_code == 409


def test_real_profiles_compose_brick():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "profiles"
    store = ProfileStore(root)
    assert "ender5" in store.listing()["printers"]
    off = store.resolve("ender5", "0.4", "pla", False)
    on = store.resolve("ender5", "0.4", "pla", True)
    assert on.process.get("staggered_perimeters") in (True, "1", 1)
    assert off.process.get("staggered_perimeters") in (False, "0", 0)  # brick layers on in base; off = the opt-out overlay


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
    assert {"base/process", "printers/ender5/machine", "nozzles/0.4/process", "filaments/pla", "overlays/no_brick_layers",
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


def test_gcode_log_delete_resend(client, settings, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    r = client.get(f"/api/jobs/{jid}/gcode")
    assert r.status_code == 200 and "cube.gcode" in r.headers["content-disposition"] and r.content
    lg = client.get(f"/api/jobs/{jid}/log").json()
    assert lg["id"] == jid and lg["status"] == "done" and isinstance(lg["log"], str)
    # a job goes only to the printer it was sliced for (ender5), never another
    assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "nope"}).status_code == 422
    r = client.post(f"/api/jobs/{jid}/resend", json={"printer": "a350"})
    assert r.status_code == 422 and "sliced for" in r.json()["detail"]
    assert client.get(f"/api/jobs/{jid}").json()["send_status"] is None
    # resend: a new attempt, so a new Idempotency-Key and a new held uckprint job
    r = client.post(f"/api/jobs/{jid}/resend", json={})
    assert r.status_code == 202
    j = wait_sent(client, jid)
    assert j["sent"] is True and j["send_printer"] == "ender5" and j["uckprint_job_id"] == "j_1"
    assert uckprint.jobs["j_1"]["spec"]["printer"] == "ender5" and uckprint.jobs["j_1"]["state"] == "held"
    uckprint.fail_submit = uckprint.problem(422, "invalid_gcode", "no G-code moves")
    assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "ender5"}).status_code == 202
    j = wait_sent(client, jid)
    assert j["send_status"] == "failed" and "422" in j["send_error"] and "no G-code moves" in j["send_error"]
    assert j["sent"] is False and j["uckprint_job_id"] is None
    keys = [u.headers["idempotency-key"] for u in uckprint.uploads]
    assert len(set(keys)) == 2  # every resend is a new uckprint job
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
    assert client.post(f"/api/jobs/{jid}/resend", json={"printer": "ender5"}).status_code == 409
    assert "missing profile" in client.get(f"/api/jobs/{jid}/log").json()["error"]
    assert client.get("/api/jobs/9999/gcode").status_code == 404
    assert client.delete(f"/api/jobs/{jid}").status_code == 204


def test_db_wrapper_and_migrations(settings):
    from uckslice.db import DB
    db = DB(settings.database_url)
    db.migrate()  # idempotent
    assert [r["version"] for r in db.all("SELECT version FROM schema_migrations")] == ["0001_initial", "0002_send_status", "0003_uckprint", "0004_catalog", "0005_benchmarks", "0006_benchmark_models", "0007_job_placed", "0008_locked_folders", "0009_laser_jobs", "0010_oauth_only", "0011_send_start", "0012_timelapse", "0013_cnc_jobs", "0014_overprint"]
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


# ---- Print: one button from the web (confirm -> ready -> upload not held / release) ------------------------------
def test_print_needs_confirm(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    assert client.post(f"/api/jobs/{jid}/print", json={}).status_code == 422
    assert uckprint.readiness["ender5"]["state"] == "needs_reset" and not uckprint.uploads


def test_print_marks_ready_and_uploads_not_held(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    r = client.post(f"/api/jobs/{jid}/print", json={"confirm": True})
    assert r.status_code == 202, r.text
    assert r.json()["status_url"] == "/printers/ender5"
    rd = uckprint.readiness["ender5"]
    assert rd["state"] == "ready" and rd["filament"] == "pla" and rd["nozzle"] == "0.4"
    j = wait_sent(client, jid)
    assert j["send_status"] == "sent"
    [job] = uckprint.jobs.values()
    assert job["spec"]["hold"] is False and job["state"] == "queued"  # uckprint starts it once idle and ready


def test_print_releases_an_uploaded_job(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/send")
    wait_sent(client, jid)
    [job] = uckprint.jobs.values()
    assert job["state"] == "held"
    assert client.post(f"/api/jobs/{jid}/print", json={"confirm": True}).status_code == 202
    assert job["state"] == "printing" and len(uckprint.jobs) == 1  # released, not uploaded twice


def test_printer_job_actions(client, uckprint):
    assert client.post("/api/printers/ender5/job-action", json={"action": "pause"}).status_code == 409
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/send")
    wait_sent(client, jid)
    [uid] = uckprint.jobs
    uckprint.current["ender5"] = uid
    for a in ("pause", "resume", "cancel"):
        assert client.post("/api/printers/ender5/job-action", json={"action": a}).status_code == 200
    assert [x[1]["action"] for x in uckprint.actions] == ["pause", "resume", "cancel"]
    assert uckprint.actions[-1][1]["reason"] == "cancelled in uckslice"
    assert client.post("/api/printers/ender5/job-action", json={"action": "explode"}).status_code == 422
    assert client.post("/api/printers/nope/job-action", json={"action": "pause"}).status_code == 404


def test_print_status_explains(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    assert client.get(f"/api/jobs/{jid}/print-status").json()["stage"] == "none"
    client.post(f"/api/jobs/{jid}/send")
    wait_sent(client, jid)
    [job] = uckprint.jobs.values()
    s = client.get(f"/api/jobs/{jid}/print-status").json()
    assert s["stage"] == "held" and s["status_url"] == "/printers/ender5"
    job.update(state="queued", blocked_reason="filament_mismatch")
    s = client.get(f"/api/jobs/{jid}/print-status").json()
    assert s["stage"] == "queued" and "doesn't match this job (PLA)" in s["message"]
    job.update(state="printing", blocked_reason=None, progress={"percent": 42.0, "remaining_s": 900})
    s = client.get(f"/api/jobs/{jid}/print-status").json()
    assert s["progress"]["percent"] == 42.0 and s["message"].startswith("Printing on")
    job.update(state="failed", error="MCU 'mcu' shutdown: Timer too close")
    s = client.get(f"/api/jobs/{jid}/print-status").json()
    assert s["stage"] == "failed" and "Timer too close" in s["message"]


def test_print_status_upload_failed(client, uckprint):
    uckprint.fail_submit = uckprint.problem(422, "validation", "bad file")
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/send")
    wait_sent(client, jid)
    s = client.get(f"/api/jobs/{jid}/print-status").json()
    assert s["stage"] == "upload_failed" and "bad file" in s["message"]


def test_print_again_after_a_failure_reprints(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/send")
    wait_sent(client, jid)
    [first] = uckprint.jobs
    assert client.post(f"/api/jobs/{jid}/print", json={"confirm": True}).status_code == 202
    uckprint.jobs[first].update(state="failed", error="the printer reset during the print")
    uckprint.readiness["ender5"].update(state="needs_reset")
    assert client.post(f"/api/jobs/{jid}/print", json={"confirm": True}).status_code == 202
    assert uckprint.reprints == [(first, {"hold": False, "require_ready": True})] and len(uckprint.uploads) == 1
    new = client.get(f"/api/jobs/{jid}").json()["uckprint_job_id"]
    assert new != first and uckprint.jobs[new]["state"] == "printing"
    assert client.get(f"/api/jobs/{jid}/print-status").json()["stage"] == "printing"
    r = client.post(f"/api/jobs/{jid}/print", json={"confirm": True})  # still printing
    assert r.status_code == 409 and r.json()["detail"] == "Printing on Creality Ender 5"



def test_print_refusal_in_words(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/send")
    wait_sent(client, jid)
    uckprint.fail_patch = uckprint.problem(409, "printer_not_ready", "x", "printer_offline")
    r = client.post(f"/api/jobs/{jid}/print", json={"confirm": True})
    assert r.status_code == 409 and r.json()["detail"].endswith("won't start it: the printer is offline")


def test_failed_print_without_error_uses_history(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/send")
    wait_sent(client, jid)
    [job] = uckprint.jobs.values()
    job.update(state="failed", error=None, history=[{"to": "printing", "reason": None},
                                                    {"to": "failed", "reason": "klipper backend disappeared"}])
    assert "klipper backend disappeared" in client.get(f"/api/jobs/{jid}/print-status").json()["message"]


def test_delete_job_with_prints(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    db = client.app.state.db
    mid = client.get(f"/api/jobs/{jid}").json().get("model_id")
    for outcome in ("failed", "completed"):
        db.execute("INSERT INTO prints(model_id, job_id, printer, outcome, source) VALUES(?,?,?,?,?)",
                   (mid, jid, "ender5", outcome, "uckprint"))
    assert client.delete(f"/api/jobs/{jid}").status_code == 204
    assert db.one("SELECT count(*) AS n FROM prints WHERE job_id=?", (jid,))["n"] == 0


def test_print_while_busy_adds_to_queue_without_confirm(client, uckprint):
    uckprint.pstate["ender5"] = "printing"
    jid = make_job(client)
    wait_done(client, jid)
    s = client.get(f"/api/jobs/{jid}/print-status").json()
    assert s["action"] == "queue" and s["printer_state"] == "printing"
    r = client.post(f"/api/jobs/{jid}/print", json={})  # nothing to confirm while it prints
    assert r.status_code == 202 and r.json()["action"] == "queue" and "queue" in r.json()["message"]
    assert uckprint.readiness["ender5"]["state"] == "needs_reset"  # not touched
    wait_sent(client, jid)
    [job] = uckprint.jobs.values()
    assert job["state"] == "queued" and job["spec"]["hold"] is False
    s = client.get(f"/api/jobs/{jid}/print-status").json()
    assert s["action"] == "none" and s["action_reason"].startswith("In the queue")
    assert client.post(f"/api/jobs/{jid}/print", json={"confirm": True}).status_code == 409  # no double print
    q = client.get("/api/printers/ender5/queue").json()
    assert [(x["job_id"], x["filament"], x["nozzle"]) for x in q] == [(jid, "pla", "0.4")]


def test_queue_remove_and_start_next(client, uckprint):
    uckprint.pstate["ender5"] = "printing"
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/print", json={})
    wait_sent(client, jid)
    [uid] = uckprint.jobs
    # still printing: start-next is refused
    assert client.post("/api/printers/ender5/start-next", json={"confirm": True}).status_code == 409
    uckprint.pstate["ender5"] = "idle"
    assert client.post("/api/printers/ender5/start-next", json={}).status_code == 422
    r = client.post("/api/printers/ender5/start-next", json={"confirm": True})
    assert r.status_code == 202 and r.json()["started"]["job_id"] == jid
    rd = uckprint.readiness["ender5"]
    assert rd["state"] == "ready" and rd["filament"] == "pla" and rd["nozzle"] == "0.4"
    # remove from the queue
    assert client.delete(f"/api/printers/ender5/queue/{uid}").status_code == 204
    assert uckprint.jobs[uid]["state"] == "cancelled" and client.get("/api/printers/ender5/queue").json() == []
    assert client.delete(f"/api/printers/ender5/queue/{uid}").status_code == 409


def test_queue_shows_jobs_uckslice_does_not_know(client, uckprint):
    uckprint.jobs["j_x"] = {"id": "j_x", "printer": "ender5", "name": "stray", "state": "queued", "position": 1,
                            "requirements": {"filament": "petg", "nozzle": "0.4"}, "source": None}
    [q] = client.get("/api/printers/ender5/queue").json()
    assert q["name"] == "stray" and q["job_id"] is None
    uckprint.jobs["j_h"] = {"id": "j_h", "printer": "ender5", "name": "held one", "state": "held", "position": 0,
                            "requirements": {"filament": "pla", "nozzle": "0.4"}, "source": None}
    q = client.get("/api/printers/ender5/queue").json()
    assert [(x["name"], x["held"]) for x in q] == [("held one", True), ("stray", False)]
    r = client.post("/api/printers/ender5/start-next", json={"confirm": True})
    assert r.status_code == 202 and r.json()["started"]["name"] == "stray"  # held jobs are skipped
    assert client.delete("/api/printers/ender5/queue/j_h").status_code == 204


def test_delete_job_takes_it_out_of_the_printer_queue(client, uckprint):
    uckprint.pstate["ender5"] = "printing"
    jid = make_job(client)
    wait_done(client, jid)
    client.post(f"/api/jobs/{jid}/print", json={})
    wait_sent(client, jid)
    [uid] = uckprint.jobs
    assert client.delete(f"/api/jobs/{jid}").status_code == 204
    assert uckprint.jobs[uid]["state"] == "cancelled"


def test_recent_prints(client, uckprint):
    jid = make_job(client)
    wait_done(client, jid)
    db = client.app.state.db
    db.execute("INSERT INTO prints(job_id, printer, outcome, source, ended_at) VALUES(?,?,?,?,now())",
               (jid, "ender5", "failed", "uckprint"))
    [p] = client.get("/api/prints/recent").json()
    assert p["job_id"] == jid and p["outcome"] == "failed" and p["filament"] == "pla" and p["job_status"] == "done"
    for outcome, verdict in (("completed", None), ("completed", "success"), ("cancelled", None), ("printing", None)):
        db.execute("INSERT INTO prints(job_id, printer, outcome, verdict, source, ended_at) VALUES(?,?,?,?,?,now())",
                   (jid, "ender5", outcome, verdict, "uckprint"))
    todo = client.get("/api/prints/recent?needs_verdict=true").json()
    assert sorted(x["outcome"] for x in todo) == ["completed", "failed"] and all(x["verdict"] is None for x in todo)
    assert len(client.get("/api/prints/recent").json()) == 5


def test_new_material_created_listed_sliced_and_deleted(editor_client):
    base = editor_client.get("/api/profiles/fragments/filaments/pla").json()["content"]
    info = {f["id"]: f for f in editor_client.get("/api/profiles").json()["filament_info"]}
    assert info["pla-plus"]["label"] == "PLA+" and info["pla-cf"]["abrasive"] and not info["pla"]["abrasive"]
    url = "/api/profiles/fragments/filaments/my-pla"
    assert editor_client.get(url).status_code == 404
    bad = editor_client.put(url, json={"content": {**base, "type": "process"}})
    assert bad.status_code in (404, 422)
    hot = editor_client.put(url, json={"content": {**base, "nozzle_temperature": ["300"]}})
    assert hot.status_code == 422  # validated like any material: over the Ender 5's limit
    r = editor_client.put(url, json={"content": {**base, "_label": "My PLA", "nozzle_temperature": ["205"]}})
    assert r.status_code == 200 and r.json()["custom"] is True
    listing = editor_client.get("/api/profiles").json()
    assert "my-pla" in listing["filaments"]
    assert {f["id"]: f["label"] for f in listing["filament_info"]}["my-pla"] == "My PLA"
    frags = {f["id"]: f for f in editor_client.get("/api/profiles/fragments").json()}
    assert frags["filaments/my-pla"]["custom"] is True and frags["filaments/pla"]["custom"] is False
    v = editor_client.post("/api/profiles/validate-compose?printer=ender5&nozzle=0.4&filament=my-pla").json()
    assert v["ok"] and v["filament"]["nozzle_temperature"] == ["205"]
    assert editor_client.delete(url).json() == {"id": "filaments/my-pla", "deleted": True}
    assert "my-pla" not in editor_client.get("/api/profiles").json()["filaments"]
    assert editor_client.put("/api/profiles/fragments/process/new", json={"content": base}).status_code in (400, 404)
    assert editor_client.put("/api/profiles/fragments/nozzles/0.5/process", json={"content": base}).status_code == 404


def test_printer_remembers_its_last_filament(client):
    assert {p["id"]: p["last_filament"] for p in client.get("/api/printers").json()}["ender5"] is None
    jid = make_job(client, filament="petg")
    wait_done(client, jid)
    assert client.get("/api/printers/ender5").json()["last_filament"] == "petg"  # last sliced
    asa = make_job(client, filament="asa")
    wait_done(client, asa)
    client.app.state.db.execute("INSERT INTO prints(job_id, printer, outcome, source, started_at) "
                                "VALUES(?,?,?,?,now())", (jid, "ender5", "completed", "uckprint"))
    assert client.get("/api/printers/ender5").json()["last_filament"] == "petg"  # last printed wins
    assert client.get("/api/printers/a350").json()["last_filament"] is None
