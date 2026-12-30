"""Overprinting through the API and MCP: multi-part 3MF parts, the mesh check, overprint jobs (fake Orca)."""
import json
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from uckslice import overprint as op
from uckslice import overprint_api
from uckslice.main import create_app
from tests.test_overprint import FLOOR, LAKE, ORCA_LIKE, RIVER, terrain

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
RES = 1.0
FILM = 0.6


def strip(land: op.HeightMap, x0: float, x1: float, y0: float = 10, y1: float = 50) -> np.ndarray:
    """A film lying on the land between x0..x1 (its underside is the land surface)."""
    X = land.xs()[None, :] + 0 * land.ys()[:, None]
    Y = land.ys()[:, None] + 0 * land.xs()[None, :]
    mask = (X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)
    return op.heightfield_solid(land.like(land.z + FILM), mask=mask, bottom=land.z)


@pytest.fixture(scope="module")
def tile(tmp_path_factory) -> bytes:
    """land (the valley with its ridge), water (a river by the ridge that collides, a lake that clears), roads."""
    land = op.HeightMap.from_function(terrain, 0, 0, 160, 60, RES)
    fine = op.HeightMap.from_function(terrain, 0, 0, 160, 60, 0.5)  # the river is only 1.5 mm wide
    water = np.concatenate([strip(fine, *RIVER), strip(land, *LAKE)])
    roads = strip(land, 140, 150, 5, 55)
    p = tmp_path_factory.mktemp("tile") / "valley.3mf"
    # written out of order: the extruder numbers give the print order
    op.write_3mf(p, [("water", water, 2), ("land", op.heightfield_solid(land), 1), ("roads", roads, 3)])
    return p.read_bytes()


@pytest.fixture
def rc(settings, tmp_path, monkeypatch):
    g = tmp_path / "orca-like.gcode"
    g.write_text(ORCA_LIKE)
    monkeypatch.setattr(overprint_api, "RES", 0.5)  # quicker; the river is still found
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(g))
    monkeypatch.setenv("FAKE_ORCA_LOG", str(tmp_path / "orca.json"))
    monkeypatch.setenv("FAKE_ORCA_MODEL_COPY", str(tmp_path / "sliced.3mf"))
    with TestClient(create_app(replace(settings, profiles_dir=PROFILES, profiles_override_dir=tmp_path / "ovr"))) as c:
        c.tmp = tmp_path
        yield c


def upload(rc, data: bytes, name: str = "valley.3mf") -> dict:
    r = rc.post("/api/models", files={"file": (name, data)})
    assert r.status_code == 201, r.text
    return r.json()


def body(mid: int, **kw) -> dict:
    return {"model_id": mid, "printer": "ender5", "nozzle": "0.4", "toolhead": {"duct": False},
            "colours": [{"part": "land", "filament": "pla"}, {"part": "water", "filament": "petg"}], **kw}


def wait_done(rc, jid):
    for _ in range(200):
        j = rc.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("timeout")


def test_read_parts_names_order_and_pieces(tile):
    parts = op.read_parts(tile)
    assert [(p.name, p.extruder) for p in parts] == [("land", 1), ("water", 2), ("roads", 3)]
    assert len(op.pieces(parts[1].tris)) == 2  # river and lake


def test_parts_endpoint(rc, tile):
    m = upload(rc, tile)
    r = rc.get(f"/api/overprint/models/{m['id']}/parts")
    assert r.status_code == 200, r.text
    parts = r.json()["parts"]
    assert [p["name"] for p in parts] == ["land", "water", "roads"]
    assert parts[1]["pieces"] == 2 and parts[1]["extruder"] == 2


def test_check_reports_the_river_and_draws_a_map(rc, tile):
    m = upload(rc, tile)
    r = rc.post("/api/overprint/check", json=body(m["id"]))
    assert r.status_code == 200, r.text
    res = r.json()
    assert not res["ok"] and not res["printable"]
    land, water = res["phases"]
    assert land["ok"] and land["min_clearance_mm"] is None
    assert not water["ok"] and water["pieces"] == 2 and water["failing_pieces"] == 1
    reg = water["regions"][0]
    assert reg["part"] == "water" and reg["solid"] == "heater_block"
    assert RIVER[0] - 1 <= reg["x_min"] and reg["x_max"] <= RIVER[1] + 1
    assert res["skipped_parts"] == ["roads"]
    assert res["map"]["png"].startswith("data:image/png;base64,")
    assert any(e["key"] == "heater_block" for e in res["map"]["legend"])
    # with allow_partial the river is left out; the lake still prints
    res = rc.post("/api/overprint/check", json=body(m["id"], allow_partial=True)).json()
    assert res["printable"] and len(res["dropped"]) == 1 and res["dropped"][0]["part"] == "water"


def test_check_refuses_bad_plans(rc, tile):
    m = upload(rc, tile)
    bad = [({"colours": [{"part": "land", "filament": "pla"}, {"part": "lava", "filament": "pla"}]}, "no part named lava"),
           ({"colours": [{"part": "land", "filament": "pla"}, {"part": "land", "filament": "petg"}]}, "only one colour"),
           ({"colours": [{"part": "land", "filament": "pla"}, {"part": "water", "filament": "unobtainium"}]},
            "unknown filament"),
           ({"printer": "nope"}, "unknown printer")]
    for change, msg in bad:
        r = rc.post("/api/overprint/check", json={**body(m["id"]), **change})
        assert r.status_code == 422 and msg in r.text, (change, r.text)
    op.write_stl(op.heightfield_solid(op.HeightMap.grid(0, 0, 10, 10, 1.0, 5.0)), rc.tmp / "cube.stl")
    stl = upload(rc, (rc.tmp / "cube.stl").read_bytes(), "cube.stl")
    r = rc.post("/api/overprint/check", json=body(stl["id"]))
    assert r.status_code == 422 and "not a 3MF" in r.text


def test_job_refused_then_partial_job_phases_the_gcode(rc, tile):
    m = upload(rc, tile)
    r = rc.post("/api/overprint/jobs", json=body(m["id"]))
    assert r.status_code == 422
    d = r.json()["detail"]
    assert any("heater_block" in e for e in d["errors"]) and d["phases"][1]["failing_pieces"] == 1

    r = rc.post("/api/overprint/jobs", json=body(m["id"], allow_partial=True))
    assert r.status_code == 202, r.text
    j = wait_done(rc, r.json()["id"])
    assert j["status"] == "done", j.get("error")
    assert j["filament"] == "pla" and j["tool"] == "fdm"
    plan = j["overprint"]
    assert [c["part"] for c in plan["colours"]] == ["land", "water"] and len(plan["dropped"]) == 1
    assert [p["part"] for p in plan["phases"]] == ["land", "water"] and plan["phases"][1]["ok"]
    g = rc.get(f"/api/jobs/{j['id']}/gcode").text
    lines = g.splitlines()
    swap = lines.index("; OVERPRINT_SWAP water petg")
    assert lines[swap + 1] == "FILAMENT_SWAP COLOR=water-petg" and "M600" not in g and "T1" not in g
    assert plan["swaps"] == 1 and op.swap_colour("water", "PLA blue") == "water-PLA-blue"
    # the slicer got both filaments, the interface shells, and the parts where the check left them
    rec = json.loads((rc.tmp / "orca.json").read_text())
    fil = rec["argv"][rec["argv"].index("--load-filaments") + 1].split(";")
    assert len(fil) == 2 and "--arrange" in rec["argv"]
    assert any(d.get("interface_shells") == "1" for d in rec["loaded"])
    sliced = op.read_parts((rc.tmp / "sliced.3mf").read_bytes())
    assert [(p.name, p.extruder) for p in sliced] == [("land", 1), ("water", 2)]
    assert len(op.pieces(sliced[1].tris)) == 1  # the lake, without the river
    lo = sliced[0].tris.reshape(-1, 3).min(0)
    assert lo[2] == pytest.approx(0, abs=1e-6)  # standing on the bed, centred on it
    v = np.concatenate([p.tris for p in sliced]).reshape(-1, 3)
    assert (v[:, 0].min() + v[:, 0].max()) / 2 == pytest.approx(230 / 2, abs=0.01)


def test_mcp_overprint_tools(rc, tile):
    from mcp.server.mcpserver.exceptions import ToolError
    from tests.test_mcp import call
    m = upload(rc, tile)
    cols = body(m["id"])["colours"]
    res = call(rc.app, "check_overprint", model_id=m["id"], printer="ender5", nozzle="0.4", colours=cols, duct=False)
    assert not res["ok"] and "map" not in res
    with pytest.raises(ToolError, match="heater_block"):
        call(rc.app, "create_overprint_job", model_id=m["id"], printer="ender5", nozzle="0.4", colours=cols,
             duct=False)
    j = call(rc.app, "create_overprint_job", model_id=m["id"], printer="ender5", nozzle="0.4", colours=cols,
             duct=False, allow_partial=True)
    assert j["status"] in ("queued", "slicing", "done") and j["overprint"]["colours"][1]["filament"] == "petg"
    assert wait_done(rc, j["id"])["status"] == "done"  # let the worker finish before the app stops
    with pytest.raises(ToolError, match="insufficient_scope"):
        call(rc.app, "create_overprint_job", scopes=("uckslice.read",), model_id=m["id"], printer="ender5",
             nozzle="0.4", colours=cols)


def test_printer_status_passes_the_filament_swap_through(rc, uckprint):
    uckprint.current["ender5"] = "j_9"
    st = rc.get("/api/printers/ender5/status").json()
    assert st["current_job"]["filament_swap"] is None  # printing, not at a swap
    uckprint.swap["ender5"] = {"color": "water-petg", "index": 1, "count": 2}
    st = rc.get("/api/printers/ender5/status").json()
    assert st["current_job"]["filament_swap"] == {"color": "water-petg", "index": 1, "count": 2}


SAMPLE = Path(__file__).parent / "fixtures" / "overprint-sample.3mf"  # terrainprint's export, a 24 mm window of it


def test_terrainprint_export_parts():
    """terrainprint's overprint 3MF: one object of components, names and extruders in model_settings.config,
    colours from basematerials."""
    parts = op.read_parts(SAMPLE.read_bytes())
    assert [(p.name, p.extruder, p.colour) for p in parts] == [
        ("land", 1, "#c9b28c"), ("water", 2, "#3f83c4"), ("roads", 3, "#55585f"), ("buildings", 4, "#b4533c")]
    land = parts[0].tris.reshape(-1, 3)
    assert land[:, 2].min() == pytest.approx(0, abs=1e-3)  # true Z: the land stands on the bed
    assert all(p.tris.reshape(-1, 3)[:, 2].min() > 0.5 for p in parts[1:])  # overlays at their height, not dropped
    assert len(op.pieces(parts[3].tris)) > 20  # every building its own piece


def test_terrainprint_export_check(rc):
    m = upload(rc, SAMPLE.read_bytes(), "sample-overprint.3mf")
    parts = rc.get(f"/api/overprint/models/{m['id']}/parts").json()["parts"]
    cols = [{"part": p["name"], "filament": f} for p, f in zip(parts, ["pla", "petg", "pla", "petg"])]
    res = rc.post("/api/overprint/check", json={**body(m["id"]), "colours": cols, "toolhead": {"duct": True}}).json()
    assert [ph["part"] for ph in res["phases"]] == ["land", "water", "roads", "buildings"]
    assert all(ph["min_clearance_mm"] is not None for ph in res["phases"][1:])
    strict = rc.post("/api/overprint/check", json={**body(m["id"]), "colours": cols, "graze_mm": 0}).json()
    # without grazes allowed, more pieces fail (film edges graze their neighbours)
    assert sum(p["failing_pieces"] for p in strict["phases"]) >= sum(p["failing_pieces"] for p in res["phases"])


def test_partial_drops_pieces_the_gcode_check_hits(tmp_path, tile):
    """allow_partial after the G-code check: the piece under a colliding region leaves the job's 3MF."""
    model = tmp_path / "job.3mf"
    model.write_bytes(tile)
    rec = {"colours": [{"part": "land", "filament": "pla"}, {"part": "water", "filament": "petg"},
                       {"part": "roads", "filament": "pla"}], "dropped": [], "offset_mm": [0, 0, 0]}
    river = op.Region(21.6, 12, 22.9, 48, 5.2, 5.2, -14.3, "heater_block", 10)
    assert overprint_api._drop_hit_pieces(model, {"water": [river]}, rec)
    parts = {p.name: p for p in op.read_parts(model.read_bytes())}
    assert len(op.pieces(parts["water"].tris)) == 1 and set(parts) == {"land", "water", "roads"}
    assert rec["dropped"][0]["part"] == "water" and rec["dropped"][0]["after"] == "gcode"
    # a colour with nothing left goes, and the extruder numbers close up
    roads = op.Region(140, 5, 150, 55, 5.2, 5.2, -2, "duct", 10)
    assert overprint_api._drop_hit_pieces(model, {"roads": [roads]}, rec)
    assert [c["part"] for c in rec["colours"]] == ["land", "water"]
    assert [(p.name, p.extruder) for p in op.read_parts(model.read_bytes())] == [("land", 1), ("water", 2)]
