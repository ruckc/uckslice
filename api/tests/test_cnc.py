from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from uckslice import cnc
from uckslice.main import create_app

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
AREA = (320.0, 350.0)
STOCK = cnc.Stock(100, 80, 20)

# a pocket 40 x 30 mm, 2 mm deep, centred on the origin: what terrainprint emits
GOOD = """; terrainprint test
G21
G90
G0 Z5
G0 X-20 Y-15
M3 P80
G4 S3
G1 Z-1 F150
G1 X20 F800
G1 Y15
G2 X-20 Y15 I-20 J0
G1 Y-15
G1 Z-2 F150
G1 X20 F800
G0 Z5
M5
"""


def errs(text, **kw):
    r = cnc.analyze(text, AREA, kw.pop("stock", STOCK), kw.pop("origin", "stock-top-center"), **kw)
    return r.errors


def test_good_toolpath_passes_and_is_summarised():
    r = cnc.analyze(GOOD, AREA, STOCK, "stock-top-center", keep_segments=True)
    assert r.errors == [] and r.warnings == []
    assert r.bounds["x"] == [-20, 20] and r.bounds["z"] == [-2, 5]
    assert r.cut_bounds["y"] == [-15, 15]  # the clockwise arc about (0, 15) dips to Y -5, inside the pocket
    assert r.cut_mm > 100 and r.rapid_mm > 0 and r.estimated_s > 0 and r.spindle_pct_max == 80
    assert r.segments and all(len(s) == 7 for s in r.segments)


@pytest.mark.parametrize("change, expect", [
    (("M3 P80", "M3 S12000"), "needs P"),
    (("G4 S3\n", ""), "dwell"),
    (("M3 P80\n", ""), "spindle off"),
    (("G0 Z5\nG0 X-20 Y-15", "G0 X-20 Y-15\nG0 Z5"), "before the first lift"),
    (("G0 Z5\nM5", "G0 X0 Y0\nM5"), "rapid X/Y move at Z -2"),
    (("G1 Z-1 F150", "G0 Z-1"), "rapid down"),
    (("G21\n", "G21\nG28\n"), "G28"),
    (("G21\n", "G21\nG53 G0 Z0\n"), "G53"),
    (("G1 X20 F800\nG1 Y15", "G1 X20 E1.5 F800\nG1 Y15"), "extrusion"),
    (("G21\n", "G21\nM104 S200\n"), "heater"),
    (("G1 Z-2 F150", "G1 Z-21 F150"), "spoilboard"),
])
def test_unsafe_toolpaths_are_refused(change, expect):
    a, b = change
    assert GOOD.count(a) == 1
    e = errs(GOOD.replace(a, b))
    assert any(expect in x for x in e), e


def test_size_stock_and_origin():
    assert any("larger than the CNC work area" in x for x in cnc.analyze(GOOD, (30, 30), None).errors)
    # front-left origin: the same toolpath runs off the stock's front and left edges
    assert any("beyond the 100 x 80 mm stock" in x for x in errs(GOOD, origin="stock-top-front-left"))
    assert errs(GOOD, stock=cnc.Stock(30, 30, 20)) and not errs(GOOD, stock=None)
    with pytest.raises(ValueError):
        cnc.analyze(GOOD, AREA, STOCK, "stock-bottom-center")


def test_machine_depth_limit():
    deep = GOOD.replace("G1 Z-2 F150", "G1 Z-21 F150")
    assert any("CNC limit of 20 mm" in x for x in errs(deep, stock=cnc.Stock(100, 80, 30), max_depth=20))
    assert not errs(GOOD, max_depth=20)


def test_inches_relative_and_comments():
    inch = "G20\nG90\nG0 Z0.2 (lift)\nG0 X1 Y1 ; to start\nM3 P50\nG4 P2000\nG1 Z-0.04 F6\nG91\nG1 X1 F30\nG90\nG0 Z0.2\nM5\n"
    r = cnc.analyze(inch, AREA, cnc.Stock(100, 100, 10), "stock-top-front-left")
    assert r.errors == [], r.errors
    assert r.bounds["x"] == [25.4, 50.8] and r.bounds["z"][0] == pytest.approx(-1.016)


@pytest.fixture
def rc(settings, tmp_path):
    with TestClient(create_app(replace(settings, profiles_dir=PROFILES, profiles_override_dir=tmp_path / "ovr"))) as c:
        yield c


def upload(rc, name, data):
    r = rc.post("/api/models", files={"file": (name, data)})
    assert r.status_code == 201, r.text
    return r.json()


BODY = {"printer": "a350", "bit": {"type": "flat", "diameter_mm": 3.175, "flutes": 2}, "spindle_rpm": 12000,
        "stock_mm": {"x": 100, "y": 80, "z": 20}, "origin": "stock-top-center", "material": "MDF",
        "sequence": {"group": "tile-42", "index": 0, "count": 2, "label": "roughing"}}


def test_cnc_file_in_catalog_job_and_send(rc, uckprint):
    m = upload(rc, "tile.cnc", GOOD.encode())
    assert m["kind"] == "cnc"
    # not sliceable, not a laser design
    r = rc.post("/api/jobs", data={"printer": "a350", "nozzle": "0.4", "filament": "pla", "model_id": m["id"]})
    assert r.status_code == 422 and "CNC" in r.text
    assert rc.post("/api/laser/jobs", json={"model_id": m["id"], "printer": "a350"}).status_code == 422
    pv = rc.post("/api/cnc/preview", json={"model_id": m["id"], "printer": "a350",
                                           "stock_mm": BODY["stock_mm"]}).json()
    assert pv["ok"] and pv["segments"] and pv["area"] == [320, 350]
    # the Ender has no CNC toolhead
    assert rc.post("/api/cnc/jobs", json={**BODY, "model_id": m["id"], "printer": "ender5"}).status_code == 422
    r = rc.post("/api/cnc/jobs", json={**BODY, "model_id": m["id"]})
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["tool"] == "cnc" and j["status"] == "done" and j["cnc"]["bit"]["diameter_mm"] == 3.175
    assert j["analysis"]["ok"] and j["cnc"]["analysis"]["size_mm"]["x"] == 40
    g = rc.get(f"/api/jobs/{j['id']}/gcode").text
    assert g.startswith(";tool: cnc\n") and "M3 P80" in g
    # the Print button never starts a CNC job
    r = rc.post(f"/api/jobs/{j['id']}/send")
    assert r.status_code == 202, r.text
    from tests.test_all import wait_sent
    assert wait_sent(rc, j["id"])["send_status"] == "sent"
    (sent,) = uckprint.jobs.values()
    assert sent["spec"]["hold"] is True and sent["spec"]["name"] == "tile 1/2 roughing"
    assert sent["requirements"] == {"tool": "cnc", "bit": {"type": "flat", "diameter_mm": 3.175, "flutes": 2},
                                    "sequence": {"group": "tile-42", "index": 0, "count": 2, "label": "roughing"}}
    assert sent["spec"]["metadata"]["cnc"] == {"spindle_rpm": 12000, "stock_mm": {"x": 100, "y": 80, "z": 20},
                                               "origin": "stock-top-center", "material": "MDF"}


def test_unsafe_cnc_file_is_refused_with_errors(rc):
    m = upload(rc, "bad.nc", GOOD.replace("M3 P80", "M3 S12000").encode())
    r = rc.post("/api/cnc/jobs", json={**BODY, "model_id": m["id"]})
    assert r.status_code == 422 and any("needs P" in e for e in r.json()["detail"]["errors"])
    assert rc.get(f"/api/models/{m['id']}").json()["versions"] == 0


def test_mcp_cnc_tools(rc):
    from tests.test_mcp import call
    from mcp.server.mcpserver.exceptions import ToolError
    m = upload(rc, "tile.cnc", GOOD.encode())
    assert call(rc.app, "check_cnc_file", model_id=m["id"], printer="a350", stock_mm=BODY["stock_mm"])["ok"]
    j = call(rc.app, "create_cnc_job", model_id=m["id"], **{k: v for k, v in BODY.items() if k != "sequence"})
    assert j["tool"] == "cnc" and j["cnc"]["sequence"] is None
    bad = upload(rc, "bad.cnc", GOOD.replace("G4 S3\n", "").encode())
    with pytest.raises(ToolError, match="dwell"):
        call(rc.app, "create_cnc_job", model_id=bad["id"], **BODY)
    with pytest.raises(ToolError, match="CNC file"):
        call(rc.app, "submit_slice_job", printer="a350", nozzle="0.4", filament="pla", brick_layers=False,
             model_id=m["id"])


def test_cnc_readiness_work_origin_and_blocked_reasons(rc, uckprint):
    url = "/api/printers/a350/readiness"
    assert rc.put(url, json={"state": "ready", "tool": "cnc"}).status_code == 422  # the bit is required
    r = rc.put(url, json={"state": "ready", "tool": "cnc", "bit": {"type": "flat", "diameter_mm": 3.175}})
    assert r.status_code == 200, r.text
    assert uckprint.readiness["a350"]["tool"] == "cnc" and uckprint.readiness["a350"]["bit"]["diameter_mm"] == 3.175
    assert rc.put("/api/printers/ender5/readiness", json={"state": "ready", "tool": "cnc",
                                                          "bit": {"type": "flat", "diameter_mm": 3}}).status_code == 422
    # plain FDM readiness still needs filament and nozzle
    assert rc.put(url, json={"state": "ready"}).status_code == 422
    assert rc.post("/api/printers/a350/control", json={"action": "set_work_origin"}).status_code == 202
    assert uckprint.controls[-1] == ("a350", {"action": "set_work_origin", "axes": ["z"]})
    assert rc.post("/api/printers/a350/control", json={"action": "set_work_origin", "axes": []}).status_code == 422
    from uckslice.main import print_message
    assert "earlier file" in print_message("queued", None, "sequence_order", {}, "A350")
