"""Calibration benchmarks: generated meshes are closed, the G-code sweep lands where it should, and a run goes from
the API through slicing, the catalog and a print to a recorded pick."""
import collections
import struct
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from uckslice import benchmarks as bm, catalog
from uckslice.main import create_app

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
ENDER = {"id": "ender5", "name": "Creality Ender 5", "bed": {"x": 230, "y": 225, "z": 300}}


def read_stl(path):
    data = Path(path).read_bytes()
    n = struct.unpack("<I", data[80:84])[0]
    return [tuple(struct.unpack("<3f", data[84 + 50 * i + 12 + 12 * k:84 + 50 * i + 24 + 12 * k]) for k in range(3))
            for i in range(n)]


def plan(key, params=None, filament="pla"):
    return bm.make_plan(key, params, ENDER, "0.4", filament)


# --- meshes ---------------------------------------------------------------------------------------------------------
def volume(tris):
    return sum((a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                + a[2] * (b[0] * c[1] - b[1] * c[0])) for a, b, c in tris) / 6


@pytest.mark.parametrize("key", list(bm.BENCHMARKS))
def test_meshes_are_closed_outward_and_centered_on_the_origin(key):
    p, _ = plan(key)
    edges = collections.Counter()
    for t in p.mesh:
        for i in range(3):
            edges[(t[i], t[(i + 1) % 3])] += 1
    assert all(n == 1 for n in edges.values()), "an edge is used twice in the same direction"
    assert all(edges[(b, a)] == 1 for a, b in edges), "an edge has no opposite: the mesh is open"
    assert volume(p.mesh) > 0  # outward-facing
    xs = [v[0] for t in p.mesh for v in t]
    ys = [v[1] for t in p.mesh for v in t]
    zs = [v[2] for t in p.mesh for v in t]
    assert min(zs) == 0  # printer-neutral: the slicer places it
    assert abs(min(xs) + max(xs)) < 1e-6 and abs(min(ys) + max(ys)) < 1e-6
    on_bed = bm.place(p.mesh, ENDER["bed"])
    x0, y0, x1, y1 = bm.footprint(on_bed)
    assert abs((x0 + x1) / 2 - 115) < 1e-6 and abs((y0 + y1) / 2 - 112.5) < 1e-6 and 0 <= x0 and x1 <= 230
    data = bm.stl(p.mesh)
    assert struct.unpack("<I", data[80:84])[0] == len(p.mesh) and len(data) == 84 + 50 * len(p.mesh)


def test_temp_tower_shape_and_sections():
    p, used = plan("temp_tower")
    assert used == {"start": 225, "end": 195, "step": 5}
    assert [s["value"] for s in p.sections] == [225, 220, 215, 210, 205, 200, 195]
    assert max(v[2] for t in p.mesh for v in t) == 70
    assert p.overrides == {"nozzle_temperature": ["225"], "nozzle_temperature_initial_layer": ["225"]}
    assert plan("temp_tower", filament="petg")[1]["start"] == 255


@pytest.mark.parametrize("key,params,msg", [
    ("temp_tower", {"start": 220, "end": 220}, "2 to"),
    ("temp_tower", {"start": 400}, "from 150 to 320"),
    ("retraction", {"step": 0}, "from 0.1"),
    ("flow", {"start": -30, "end": 30, "step": 1}, "2 to 11"),
])
def test_bad_params(key, params, msg):
    with pytest.raises(bm.BenchmarkError, match=msg):
        plan(key, params)


def test_unknown_benchmark():
    with pytest.raises(bm.BenchmarkError) as e:
        plan("nope")
    assert e.value.status == 404


# --- G-code edits ---------------------------------------------------------------------------------------------------
def layers(top, dz=0.2, body=lambda z: [], start="M83\n"):
    out = [start.rstrip("\n"), "G1 E5 F200 ; prime"]
    z = dz
    while z <= top + 1e-9:
        out += [";LAYER_CHANGE", f";Z:{z:g}", ";HEIGHT:0.2", "G92 E0"] + body(z)
        z = round(z + dz, 4)
    return "\n".join(out) + "\n"


def run_post(tmp_path, rec, text):
    f = tmp_path / "x.gcode"
    f.write_text(text)
    summary = bm.postprocess(f, rec)
    return f.read_text().splitlines(), summary


def test_temperature_inserted_at_block_boundaries(tmp_path):
    p, used = plan("temp_tower", {"start": 220, "end": 210, "step": 5})
    out, s = run_post(tmp_path, p.record("temp_tower", used, "°C"), layers(30))
    temps = [(out[i - 1], ln) for i, ln in enumerate(out) if ln.startswith("M104")]
    assert [t[1].split(";")[0].strip() for t in temps] == ["M104 S215", "M104 S210"]
    assert [t[0] for t in temps] == [";Z:10.2", ";Z:20.2"]  # first layer above each boundary
    assert s == {"edits": 2}


def test_pressure_advance_from_the_first_layer(tmp_path):
    p, used = plan("pressure_advance", {"start": 0, "end": 0.04, "step": 0.02})
    out, _ = run_post(tmp_path, p.record("pressure_advance", used, "K"), layers(6))
    ks = [ln.split(";")[0].strip() for ln in out if ln.startswith("M900")]
    assert ks == ["M900 K0", "M900 K0.02", "M900 K0.04"]
    assert out[out.index(";Z:0.2") + 1].startswith("M900 K0 ")


def test_retraction_lengths_per_section(tmp_path):
    p, used = plan("retraction", {"start": 0.5, "end": 1.0, "step": 0.5})

    def body(z):
        return ["G1 X10 Y10 E0.5", "G1 E-0.8 F2100", "G1 Z" + f"{z + 0.4:g}", "G1 X40 Y10 F9000", "G1 E0.8 F2100",
                "G1 X50 Y10 E0.4"]
    out, s = run_post(tmp_path, p.record("retraction", used, "mm"), layers(4, body=body))
    retracts = [ln for ln in out if "uckslice retraction" in ln]
    assert retracts[0].startswith("G1 E-0.50000 F2100") and retracts[-1].startswith("G1 E-1.00000 F2100")
    unretracts = [ln for ln in out if "uckslice unretract" in ln]
    assert len(unretracts) == len(retracts) == 20 and unretracts[-1].startswith("G1 E1.00000")
    assert "G1 E5 F200 ; prime" in out  # start G-code untouched
    assert s["edits"] == 20


def test_flow_scales_each_pad(tmp_path):
    p, used = plan("flow", {"start": -10, "end": 10, "step": 10})
    pitch = 18

    def body(z):  # one extrusion inside each of the 3 pads, starting at x=100
        lines = []
        for i in range(3):
            x = 100 + i * pitch
            lines += [f"G1 X{x} Y50 F9000", f"G1 X{x + 15} Y50 E1"]
        return lines
    out, _ = run_post(tmp_path, p.record("flow", used, "%"), layers(0.4, body=body))
    es = [ln for ln in out if ln.startswith("G1 X") and " E" in ln]
    assert es[0].endswith("E0.90000") and es[1].endswith("E1") and es[2].endswith("E1.10000")


def test_flow_pads_turned_on_the_plate(tmp_path):
    p, used = plan("flow", {"start": -10, "end": 10, "step": 10})
    p.post["angle"] = 90  # the plate turned the row: pads now run along +Y

    def body(z):  # Y-only moves, so a move's pad comes from its Y midpoint
        lines = []
        for i in range(3):
            y = 60 + i * 18
            lines += [f"G1 X100 Y{y} F9000", f"G1 Y{y + 15} E1"]
        return lines
    out, _ = run_post(tmp_path, p.record("flow", used, "%"), layers(0.4, body=body))
    es = [ln for ln in out if ln.startswith("G1 Y") and " E" in ln]
    assert [e.split("E")[-1] for e in es[:3]] == ["0.90000", "1", "1.10000"]


def test_placement_turns_and_moves_and_must_fit():
    p, _ = plan("flow")  # 9 pads in a row along X: 159 mm wide, 18 deep (with the tab)
    flat = bm.footprint(bm.place(p.mesh, ENDER["bed"]))
    turned = bm.footprint(bm.place(p.mesh, ENDER["bed"], 60, 100, 90))
    assert round(flat[2] - flat[0]) == 159 and round(turned[3] - turned[1]) == 159
    assert abs((turned[0] + turned[2]) / 2 - 60) < 1e-6 and abs((turned[1] + turned[3]) / 2 - 100) < 1e-6
    with pytest.raises(bm.BenchmarkError, match="doesn't fit on the bed"):
        bm.place(p.mesh, ENDER["bed"], 20, 100, 0)


def test_needs_relative_e_and_layers(tmp_path):
    p, used = plan("retraction")
    with pytest.raises(bm.BenchmarkError, match="relative extrusion"):
        run_post(tmp_path, p.record("retraction", used, "mm"), layers(1, start="M82\n"))
    with pytest.raises(bm.BenchmarkError, match="no ;Z: markers"):
        run_post(tmp_path, p.record("retraction", used, "mm"), "M83\nG1 X1 E1\n")
    cube, _ = plan("cube")
    assert run_post(tmp_path, cube.record("cube", {}, ""), "G28\n")[1] == {}  # nothing to edit


# --- API, catalog and prints ----------------------------------------------------------------------------------------
@pytest.fixture
def rc(settings, tmp_path, monkeypatch):
    g = tmp_path / "layers.gcode"
    g.write_text(layers(70))
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(g))
    with TestClient(create_app(replace(settings, profiles_dir=PROFILES, profiles_override_dir=tmp_path / "ovr"))) as c:
        yield c


def wait_done(client, jid):
    for _ in range(200):
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_run_benchmark_end_to_end(rc, uckprint, settings):
    lst = rc.get("/api/benchmarks/ender5/0.4/petg").json()
    assert [b["key"] for b in lst] == list(bm.BENCHMARKS)
    tt = next(b for b in lst if b["key"] == "temp_tower")
    assert tt["defaults"] == {"start": 255, "end": 225, "step": 5} and tt["unit"] == "°C"
    assert [p["key"] for p in tt["params"]] == ["start", "end", "step"]

    r = rc.post("/api/benchmarks/temp_tower/jobs",
                json={"printer": "ender5", "nozzle": "0.4", "filament": "pla", "params": {"start": 220, "end": 205}})
    assert r.status_code == 201, r.text
    j = wait_done(rc, r.json()["id"])
    assert j["status"] == "done", j["error"]
    assert j["benchmark"]["key"] == "temp_tower" and [s["value"] for s in j["benchmark"]["sections"]] == [220, 215, 210, 205]
    assert j["effective_overrides"]["nozzle_temperature"] == ["220"]
    gcode = rc.get(f"/api/jobs/{j['id']}/gcode").text
    assert "M104 S215 ; uckslice temp tower" in gcode and "M104 S205" in gcode

    m = rc.get(f"/api/models/{j['model_id']}").json()
    # filed under the benchmark's one catalog model (its defaults); the run's own parameters are on the job
    assert m["name"] == "Temperature tower (7 blocks)" and m["tags"] == ["calibration", "temp-tower"]
    assert [f["name"] for f in m["folder_path"]] == ["Calibration"]
    assert m["gcode_versions"][0]["benchmark"]["sections"][1]["label"] == "215 °C"
    assert "post" not in m["gcode_versions"][0]["benchmark"]
    # the same run again: same model, a second version
    j2 = wait_done(rc, rc.post("/api/benchmarks/temp_tower/jobs", json={
        "printer": "ender5", "nozzle": "0.4", "filament": "pla", "params": {"start": 220, "end": 205}}).json()["id"])
    assert j2["model_id"] == j["model_id"]
    assert j["benchmark"]["placement"] == {"x": None, "y": None, "rot_z": 0.0}  # the bed's center
    # the plate's placement: catalogued model unchanged (printer-neutral), the job's file is turned and moved
    j3 = rc.post("/api/benchmarks/temp_tower/jobs", json={
        "printer": "ender5", "nozzle": "0.4", "filament": "pla", "params": {"start": 220, "end": 205},
        "placement": {"x": 60, "y": 70, "rot_z": 45}}).json()
    assert j3["model_id"] == j["model_id"] and j3["benchmark"]["placement"] == {"x": 60, "y": 70, "rot_z": 45}
    mesh = read_stl(rc.app.state.s.data_dir / "jobs" / str(j3["id"]) / j3["model_name"])
    x0, y0, x1, y1 = bm.footprint(mesh)
    assert abs((x0 + x1) / 2 - 60) < 1e-4 and abs((y0 + y1) / 2 - 70) < 1e-4
    off = rc.post("/api/benchmarks/temp_tower/jobs", json={
        "printer": "ender5", "nozzle": "0.4", "filament": "pla", "placement": {"x": 2, "y": 2}})
    assert off.status_code == 422 and "doesn't fit" in off.json()["detail"]

    # printed via uckprint, then judged with a pick
    w = rc.app.state.watcher
    uckprint.jobs["u_7"] = {"id": "u_7", "name": "tower"}
    ev = {"job_id": "u_7", "printer": "ender5", "source_ref": f"uckslice:{j['id']}"}
    w.handle("job.state", {**ev, "from": "starting", "to": "printing"})
    w.handle("job.state", {**ev, "from": "printing", "to": "completed"})
    p = rc.get(f"/api/models/{j['model_id']}").json()["prints"][0]
    assert rc.patch(f"/api/prints/{p['id']}", json={"pick": 212}).status_code == 422  # not a section
    r = rc.patch(f"/api/prints/{p['id']}", json={"pick": 215, "verdict": "success", "notes": "best bridges"})
    assert r.status_code == 200 and r.json()["pick"] == 215
    res = rc.get("/api/benchmarks/results").json()
    assert len(res) == 1
    assert res[0]["printer"] == "ender5" and res[0]["filament"] == "pla" and res[0]["benchmark"] == "temp_tower"
    assert res[0]["result"]["pick"] == 215 and res[0]["result"]["pick_label"] == "215 °C" and res[0]["prints"] == 1


def test_run_errors(rc):
    base = {"printer": "ender5", "nozzle": "0.4", "filament": "pla"}
    assert rc.post("/api/benchmarks/nope/jobs", json=base).status_code == 404
    assert rc.post("/api/benchmarks/temp_tower/jobs", json={**base, "printer": "x"}).status_code == 422
    assert rc.post("/api/benchmarks/temp_tower/jobs", json={**base, "filament": "unobtainium"}).status_code == 422
    r = rc.post("/api/benchmarks/temp_tower/jobs", json={**base, "params": {"step": 0}})
    assert r.status_code == 422 and "Step" in r.text


def test_every_benchmark_slices(rc):
    for key in bm.BENCHMARKS:
        r = rc.post(f"/api/benchmarks/{key}/jobs", json={"printer": "a350", "nozzle": "0.4", "filament": "pla"})
        assert r.status_code == 201, (key, r.text)
        j = wait_done(rc, r.json()["id"])
        assert j["status"] == "done", (key, j["error"])


def test_mcp_tools(rc, uckprint):
    from tests.test_mcp import call
    app = rc.app
    lst = call(app, "list_benchmarks", printer="ender5", nozzle="0.4", filament="pla")
    assert {b["key"] for b in lst} == set(bm.BENCHMARKS)
    j = call(app, "run_benchmark", benchmark="flow", printer="ender5", nozzle="0.4", filament="pla",
             params={"start": -10, "end": 10, "step": 10})
    assert j["benchmark"]["key"] == "flow" and len(j["benchmark"]["sections"]) == 3
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="unknown benchmark"):
        call(app, "run_benchmark", benchmark="nope", printer="ender5", nozzle="0.4", filament="pla")
    assert call(app, "calibration_results") == []


def test_seeded_benchmark_models_in_the_catalog(settings, tmp_path, uckprint):
    s = replace(settings, profiles_dir=PROFILES, profiles_override_dir=tmp_path / "ovr", seed_benchmarks=True)
    with TestClient(create_app(s)) as c:
        cal = c.get("/api/folders").json()["folders"]
        # one printer-neutral model per benchmark (the first layer too: runs generate it for the printer's bed)
        n = len(bm.BENCHMARKS)
        assert [f["name"] for f in cal] == ["Calibration"] and cal[0]["models"] == n and cal[0]["locked"]
        models = c.get("/api/models", params={"folder_id": cal[0]["id"]}).json()
        assert {m["benchmark"] for m in models} == set(bm.BENCHMARKS)
        lst = c.get("/api/benchmarks/a350/0.4/pla").json()
        tt = next(b for b in lst if b["key"] == "temp_tower")
        m = c.get(f"/api/models/{tt['model_id']}").json()
        assert m["benchmark"] == "temp_tower" and m["name"] == "Temperature tower (7 blocks)"
        ender = {b["key"]: b["model_id"] for b in c.get("/api/benchmarks/ender5/0.4/pla").json()}
        assert all(b["model_id"] == ender[b["key"]] for b in lst)
        fl = c.get(f"/api/models/{ender['first_layer']}").json()
        assert fl["name"] == "First layer" and fl["filename"] == "first-layer.stl"
        # an old unused default (e.g. a per-printer copy from before) is removed on the next start
        old = bm.stl(bm.place(bm.make_plan("cube", None, ENDER, "0.4", "pla")[0].mesh, ENDER["bed"]), "old")
        o, _ = catalog.add_model_bytes(c.app.state.db, s.data_dir, old, "cube-20mm.stl", name="20 mm calibration cube",
                                       folder_id=cal[0]["id"], internal=True)
        c.app.state.db.execute("UPDATE models SET benchmark='cube' WHERE id=?", (o["id"],))
    with TestClient(create_app(s)) as c:  # restart: nothing added twice, the old copy is gone
        assert c.get("/api/folders").json()["folders"][0]["models"] == n
        assert c.get(f"/api/models/{o['id']}").status_code == 404


def test_calibration_models_and_folder_are_locked(rc, uckprint):
    rc.get("/api/benchmarks/ender5/0.4/pla")  # catalogs the benchmark models
    folders = rc.get("/api/folders").json()["folders"]
    cal = next(f for f in folders if f["name"] == "Calibration")
    assert cal["locked"]
    mid = rc.get("/api/models", params={"folder_id": cal["id"]}).json()[0]["id"]
    assert rc.patch(f"/api/models/{mid}", json={"name": "mine"}).status_code == 403
    assert rc.patch(f"/api/models/{mid}", json={"tags": ["x"]}).status_code == 403
    assert rc.patch(f"/api/models/{mid}", json={"folder_id": None}).status_code == 403
    assert rc.delete(f"/api/models/{mid}").status_code == 403
    assert rc.patch(f"/api/folders/{cal['id']}", json={"name": "Cal"}).status_code == 403
    assert rc.delete(f"/api/folders/{cal['id']}").status_code == 403
    assert rc.post("/api/folders", json={"name": "sub", "parent_id": cal["id"]}).status_code == 403
    # nothing of the user's goes in
    up = rc.post("/api/models", files={"file": ("mine.stl", bm.stl(bm.box(0, 0, 0, 5, 5, 5)))}).json()
    assert rc.patch(f"/api/models/{up['id']}", json={"folder_id": cal["id"]}).status_code == 403
    r = rc.post("/api/models", data={"folder_id": str(cal["id"])},
                files={"file": ("other.stl", bm.stl(bm.box(0, 0, 0, 6, 6, 6)))})
    assert r.status_code == 403
    # the print log still works on them
    assert rc.post(f"/api/models/{mid}/prints", json={"printer": "ender5", "outcome": "completed", "verdict": "success"}).status_code == 201


def test_first_layer_is_generated_for_the_printer(rc, uckprint):
    def preview(printer):
        r = rc.post("/api/benchmarks/first_layer/preview", json={"printer": printer, "nozzle": "0.4", "filament": "pla"})
        assert r.status_code == 200 and r.headers["content-type"] == "model/stl"
        mesh = bm.read_stl(r.content)
        x0, y0, x1, y1 = bm.footprint(mesh)
        return x1 - x0, y1 - y0
    ender, a350 = preview("ender5"), preview("a350")
    assert ender == pytest.approx((230 - 50, 225 - 50)) and a350 == pytest.approx((320 - 50, 350 - 50))
    info = {b["key"]: b for b in rc.get("/api/benchmarks/a350/0.4/pla").json()}
    assert info["first_layer"]["movable"] is False and info["cube"]["movable"] is True
    # a placement is ignored: its squares span the bed
    j = rc.post("/api/benchmarks/first_layer/jobs", json={"printer": "a350", "nozzle": "0.4", "filament": "pla",
                                                         "placement": {"x": 50, "y": 50, "rot_z": 30}})
    assert j.status_code == 201, j.text
    assert j.json()["benchmark"]["placement"] == {"x": None, "y": None, "rot_z": 0.0}
    assert j.json()["model_id"] == info["first_layer"]["model_id"]


def test_benchy(rc, uckprint, benchy_stl, monkeypatch):
    p, _ = plan("benchy")
    x0, y0, x1, y1 = bm.footprint(p.mesh)
    assert (x1 - x0, y1 - y0) == pytest.approx((60, 31)) and min(v[2] for t in p.mesh for v in t) == 0
    assert [s["label"] for s in p.sections][:2] == ["hull", "bridge"]
    # an image without the file doesn't offer it
    monkeypatch.setattr(bm, "BENCHY_STL", benchy_stl.parent / "missing.stl")
    assert "benchy" not in {b["key"] for b in rc.get("/api/benchmarks/ender5/0.4/pla").json()}
    r = rc.post("/api/benchmarks/benchy/jobs", json={"printer": "ender5", "nozzle": "0.4", "filament": "pla"})
    assert r.status_code == 503
