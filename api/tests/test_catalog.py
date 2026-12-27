import os
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from uckslice import catalog
from uckslice.main import create_app

PROFILES = Path(__file__).resolve().parents[2] / "profiles"  # real profiles: overrides need the settings catalog

STL = b"solid cube\nendsolid cube\n"


def upload(client, data=STL, filename="cube.stl", **form):
    r = client.post("/api/models", files={"file": (filename, data)}, data=form)
    assert r.status_code == 201, r.text
    return r.json()


def wait_done(client, jid):
    for _ in range(100):
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("timeout")


def slice_job(client, model_id=None, with_file=None, data=STL, filename="cube.stl", **form):
    """Upload a file (default), slice catalog model model_id, or both (with_file=True)."""
    fields = {"printer": "ender5", "nozzle": "0.4", "filament": "pla", **form}
    if model_id is not None:
        fields["model_id"] = str(model_id)
    send_file = model_id is None if with_file is None else with_file
    files = {"model": (filename, data)} if send_file else None
    r = client.post("/api/jobs", files=files, data=fields)
    assert r.status_code == 202, r.text
    return wait_done(client, r.json()["id"])


def test_upload_dedupes_and_validates(client, settings):
    m = upload(client, name="Cube", tags="Calibration, small ,calibration")
    assert m["created"] and m["name"] == "Cube" and m["tags"] == ["calibration", "small"]
    assert m["folder_id"] is None and m["versions"] == 0 and m["stats"]["prints"] == 0
    again = upload(client, filename="other-name.stl")
    assert again["id"] == m["id"] and again["created"] is False and again["name"] == "Cube"
    assert (settings.data_dir / "catalog" / m["sha256"] / "cube.stl").read_bytes() == STL
    assert client.get(f"/api/models/{m['id']}/file").content == STL
    r = client.post("/api/models", files={"file": ("x.exe", b"MZ")})
    assert r.status_code == 422 and "unsupported" in r.text
    assert client.post("/api/models", files={"file": ("e.stl", b"")}).status_code == 422
    assert client.post("/api/models", files={"file": ("t.stl", b"x")}, data={"tags": "bad<tag>"}).status_code == 422


def test_folders_tree_moves_and_filters(client):
    db = client.app.state.db
    parts = client.post("/api/folders", json={"name": "Parts"}).json()
    garage = client.post("/api/folders", json={"name": "Garage", "parent_id": parts["id"]}).json()
    assert client.post("/api/folders", json={"name": "garage", "parent_id": parts["id"]}).status_code == 409
    assert client.post("/api/folders", json={"name": "a/b"}).status_code == 422
    assert client.patch(f"/api/folders/{parts['id']}", json={"parent_id": garage["id"], "move": True}).status_code == 422
    a = upload(client, b"solid a", "hook.stl", folder_id=str(garage["id"]), tags="hook")
    b = upload(client, b"solid b", "bracket.3mf", tags="bracket,garage")
    tree = client.get("/api/folders").json()
    assert tree["total"] == 2 and tree["unfiled"] == 1
    assert tree["folders"][0]["name"] == "Parts" and tree["folders"][0]["children"][0]["models"] == 1
    ids = lambda r: sorted(m["id"] for m in r.json())  # noqa: E731
    assert ids(client.get(f"/api/models?folder_id={parts['id']}")) == []
    assert ids(client.get(f"/api/models?folder_id={parts['id']}&recursive=true")) == [a["id"]]
    assert ids(client.get("/api/models?unfiled=true")) == [b["id"]]
    assert ids(client.get("/api/models?tag=garage&tag=bracket")) == [b["id"]]
    assert ids(client.get("/api/models?q=HOOK")) == [a["id"]]
    assert ids(client.get("/api/models?q=100%")) == []
    r = client.patch(f"/api/models/{b['id']}", json={"folder_id": garage["id"], "tags": ["Bracket"], "notes": "M4"})
    assert r.json()["folder_path"] == [{"id": parts["id"], "name": "Parts"}, {"id": garage["id"], "name": "Garage"}]
    assert r.json()["tags"] == ["bracket"] and r.json()["notes"] == "M4"
    assert client.get("/api/tags").json() == [{"tag": "bracket", "models": 1}, {"tag": "hook", "models": 1}]
    # deleting a folder keeps what is in it: models and subfolders move up
    tmp = client.post("/api/folders", json={"name": "Tmp", "parent_id": parts["id"]}).json()
    sub = client.post("/api/folders", json={"name": "Sub", "parent_id": tmp["id"]}).json()
    client.patch(f"/api/models/{a['id']}", json={"folder_id": tmp["id"]})
    assert client.delete(f"/api/folders/{tmp['id']}").status_code == 204
    assert client.get(f"/api/models/{a['id']}").json()["folder_id"] == parts["id"]
    assert client.patch(f"/api/folders/{sub['id']}", json={"name": "Sub"}).json()["parent_id"] == parts["id"]
    client.patch(f"/api/models/{a['id']}", json={"folder_id": None})
    dup = client.post("/api/folders", json={"name": "Garage", "parent_id": sub["id"]}).json()
    assert client.delete(f"/api/folders/{sub['id']}").status_code == 409  # Parts already has a Garage
    client.delete(f"/api/folders/{dup['id']}")
    client.delete(f"/api/folders/{sub['id']}")
    r = client.patch(f"/api/folders/{garage['id']}", json={"move": True, "parent_id": None, "name": "Shed"})
    assert r.json()["parent_id"] is None and r.json()["name"] == "Shed"
    assert client.delete(f"/api/folders/{parts['id']}").status_code == 204
    client.delete(f"/api/models/{a['id']}")
    client.delete(f"/api/models/{b['id']}")
    assert client.delete(f"/api/folders/{garage['id']}").status_code == 204
    assert db.one("SELECT count(*) AS n FROM model_tags")["n"] == 0


@pytest.fixture
def rc(settings, tmp_path):
    with TestClient(create_app(replace(settings, profiles_dir=PROFILES, profiles_override_dir=tmp_path / "ovr"))) as c:
        yield c


def test_every_slice_is_a_version_with_settings_and_slicer(rc, settings):
    client = rc
    j1 = slice_job(client)  # plain upload: catalogued
    assert j1["status"] == "done" and j1["model_id"]
    mid = j1["model_id"]
    assert j1["slicer_version"] == "OrcaSlicer 2.5.4-fake" and len(j1["gcode_sha256"]) == 64
    assert j1["gcode_meta"]["estimated_time"] == "12m 3s" and j1["gcode_meta"]["layer_count"] == "50"
    # slicing the catalog file links it into the job (hard link when possible)
    j2 = slice_job(client, model_id=mid)
    assert j2["model_id"] == mid and j2["settings_sha256"] == j1["settings_sha256"]  # same settings
    m = client.get(f"/api/models/{mid}").json()
    src = settings.data_dir / "catalog" / m["sha256"] / m["filename"]
    job_copy = settings.data_dir / "jobs" / str(j2["id"]) / m["filename"]
    assert job_copy.read_bytes() == STL and os.stat(job_copy).st_ino == os.stat(src).st_ino
    # an arranged upload as a version of the same model; different settings change the hash
    j3 = slice_job(client, model_id=mid, with_file=True, data=b"solid arranged", filename="cube.stl",
                   overrides='{"wall_loops": "4"}')
    assert j3["model_id"] == mid and j3["settings_sha256"] != j1["settings_sha256"]
    assert client.get("/api/models").json()[0]["versions"] == 3 and len(client.get("/api/models").json()) == 1
    s = client.get(f"/api/jobs/{j3['id']}/settings").json()
    assert set(s) == {"machine", "process", "filament"} and s["process"]["wall_loops"] == "4"
    versions = client.get(f"/api/models/{mid}").json()["gcode_versions"]
    assert [v["job_id"] for v in versions] == [j3["id"], j2["id"], j1["id"]]
    assert versions[0]["overrides"] == {"wall_loops": "4"} and versions[0]["slicer_version"] == "OrcaSlicer 2.5.4-fake"
    r = client.post("/api/jobs", data={"printer": "ender5", "nozzle": "0.4", "filament": "pla", "model_id": "999"})
    assert r.status_code == 422
    assert client.post("/api/jobs", data={"printer": "ender5", "nozzle": "0.4", "filament": "pla"}).status_code == 422


def ev(jid, to, frm="starting", uid="u_1", printer="ender5", at=None):
    return {"job_id": uid, "printer": printer, "from": frm, "to": to, "source_ref": f"uckslice:{jid}",
            **({"at": at} if at else {})}


def test_prints_logged_from_uckprint_events_and_judged(client, uckprint):
    j = slice_job(client)
    w = client.app.state.watcher
    uckprint.jobs["u_1"] = {"id": "u_1", "name": "cube", "end_reason": "spaghetti"}
    w.handle("job.state", ev(j["id"], "queued", "held"))  # not printing yet: nothing logged
    w.handle("job.state", ev(j["id"], "printing", at="2026-12-22T10:00:00Z"))
    w.handle("job.state", ev(j["id"], "printing"))  # repeated: still one row
    m = client.get(f"/api/models/{j['model_id']}").json()
    assert len(m["prints"]) == 1 and m["prints"][0]["outcome"] == "printing"
    assert m["prints"][0]["started_at"].startswith("2026-12-22 10:00:00")
    w.handle("job.state", ev(j["id"], "failed", "printing"))
    p = client.get(f"/api/models/{j['model_id']}").json()["prints"][0]
    assert p["outcome"] == "failed" and p["end_reason"] == "spaghetti" and p["job_id"] == j["id"]
    m = client.get(f"/api/models/{j['model_id']}").json()
    assert m["stats"]["failures"] == 1 and m["gcode_versions"][0]["stats"]["prints"] == 1
    # a person overrides: it was fine in the end
    r = client.patch(f"/api/prints/{p['id']}", json={"verdict": "success", "notes": "only the brim lifted"})
    assert r.json()["verdict"] == "success" and r.json()["notes"] == "only the brim lifted"
    m = client.get(f"/api/models/{j['model_id']}").json()
    assert m["stats"]["successes"] == 1 and m["stats"]["failures"] == 0
    assert client.patch(f"/api/prints/{p['id']}", json={"verdict": "meh"}).status_code == 422
    # other systems' jobs and unknown refs are ignored
    w.handle("job.state", {"job_id": "x", "printer": "ender5", "from": "starting", "to": "printing",
                           "source_ref": "other:1"})
    assert len(client.get(f"/api/models/{j['model_id']}").json()["prints"]) == 1
    # a version with print history is kept
    assert client.delete(f"/api/jobs/{j['id']}").status_code == 409
    assert client.delete(f"/api/prints/{p['id']}").status_code == 409  # failed, but judged a success: history


def test_manual_print_log(client, uckprint):
    j = slice_job(client)
    other = upload(client, b"solid other", "other.stl")
    url = f"/api/models/{j['model_id']}/prints"
    r = client.post(url, json={"printer": "a350", "outcome": "completed", "verdict": "failure",
                               "notes": "printed from SD card", "job_id": j["id"], "printed_at": "2026-12-01T08:00:00Z"})
    assert r.status_code == 201 and r.json()["source"] == "manual" and r.json()["started_at"].startswith("2026-12-01")
    assert client.post(url, json={"printer": "nope", "outcome": "completed"}).status_code == 422
    assert client.post(f"/api/models/{other['id']}/prints",
                       json={"printer": "a350", "outcome": "completed", "job_id": j["id"]}).status_code == 422
    assert client.patch(f"/api/prints/{r.json()['id']}", json={"outcome": "failed"}).json()["outcome"] == "failed"
    assert client.delete(f"/api/prints/{r.json()['id']}").status_code == 204


def test_reconcile_and_position_survive_restart(client, uckprint):
    from uckslice.uckprint_events import UckprintWatcher
    j = slice_job(client)
    st = client.app.state
    uckprint.jobs["u_9"] = {"id": "u_9", "printer": "ender5", "state": "completed", "started_at": "2026-12-22T09:00:00Z",
                            "ended_at": "2026-12-22T09:30:00Z", "source": {"system": "uckslice", "ref": str(j["id"])}}
    uckprint.jobs["u_10"] = {"id": "u_10", "printer": "ender5", "state": "held", "started_at": None,
                             "source": {"system": "uckslice", "ref": str(j["id"])}}
    w = UckprintWatcher(st.db, st.uckprint, st.printers, st.push)
    assert w.reconcile() == 2
    prints = client.get(f"/api/models/{j['model_id']}").json()["prints"]
    assert [(p["uckprint_job_id"], p["outcome"]) for p in prints] == [("u_9", "completed")]
    assert w.reconcile() == 2 and len(client.get(f"/api/models/{j['model_id']}").json()["prints"]) == 1  # idempotent
    w.last_id = "42"
    w._save_position(force=True)
    assert UckprintWatcher(st.db, st.uckprint, st.printers, st.push).last_id == "42"


def test_backfill_catalogues_old_jobs(client, settings):
    db = client.app.state.db
    d = settings.data_dir / "jobs" / "old"
    d.mkdir(parents=True)
    (d / "legacy.stl").write_bytes(b"solid legacy")
    jid = db.insert("INSERT INTO jobs(printer,status,model_name,model_path) VALUES('ender5','done','legacy.stl',?) "
                    "RETURNING id", (str(d / "legacy.stl"),))
    assert catalog.backfill(db, settings.data_dir) == 1
    mid = db.one("SELECT model_id FROM jobs WHERE id=?", (jid,))["model_id"]
    assert client.get(f"/api/models/{mid}").json()["name"] == "legacy"
    assert catalog.backfill(db, settings.data_dir) == 0


def test_delete_model_removes_file_and_history(client, settings, uckprint):
    j = slice_job(client)
    mid = j["model_id"]
    client.post(f"/api/models/{mid}/prints", json={"printer": "ender5", "outcome": "completed"})
    sha = client.get(f"/api/models/{mid}").json()["sha256"]
    assert client.delete(f"/api/models/{mid}").status_code == 204
    assert not (settings.data_dir / "catalog" / sha).exists()
    assert client.get(f"/api/jobs/{j['id']}").json()["model_id"] is None  # the job itself stays
    assert client.get(f"/api/models/{mid}").status_code == 404


@pytest.mark.parametrize("bad", ["", " ", "x" * 81])
def test_bad_folder_names(client, bad):
    assert client.post("/api/folders", json={"name": bad}).status_code == 422


def test_placed_uploads_keep_their_position(client):
    """The plate's arrangement is sliced where it is (no arranging); a file as uploaded is centered by the slicer."""
    db = client.app.state.db
    m = upload(client)
    plain = slice_job(client)
    placed = slice_job(client, model_id=m["id"], with_file=True, placed="true")
    catalog_only = slice_job(client, model_id=m["id"], placed="true")  # no upload: nothing was placed
    flags = {r["id"]: r["placed"] for r in db.all("SELECT id, placed FROM jobs")}
    assert flags[plain["id"]] is False and flags[placed["id"]] is True and flags[catalog_only["id"]] is False
