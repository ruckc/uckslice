import io
import re

import pytest
from PIL import Image

from uckslice import laser
from uckslice.laser import LaserError, LaserParams

AREA = (320.0, 350.0)  # the A350's laser work area

SQUARE = b"""<svg xmlns="http://www.w3.org/2000/svg" width="20mm" height="10mm" viewBox="0 0 20 10">
<rect x="0" y="0" width="20" height="10" fill="none" stroke="black"/>
</svg>"""

CIRCLE = b"""<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10">
<circle cx="5" cy="5" r="5"/>
</svg>"""


def moves(g: str, cmd: str) -> list[tuple[float, float]]:
    out = []
    for line in g.splitlines():
        if line.startswith(cmd + " "):
            x = re.search(r"X(-?[\d.]+)", line)
            y = re.search(r"Y(-?[\d.]+)", line)
            if x and y:
                out.append((float(x.group(1)), float(y.group(1))))
    return out


def test_svg_units_are_mm():
    polys = laser.svg_polylines(SQUARE)
    x0, y0, x1, y1 = laser.bounds(polys)
    assert x1 - x0 == pytest.approx(20, abs=0.01)
    assert y1 - y0 == pytest.approx(10, abs=0.01)


def test_curves_are_flattened_within_tolerance():
    polys = laser.svg_polylines(CIRCLE, tolerance=0.05)
    pts = [p for pl in polys for p in pl]
    assert len(pts) > 100
    cx = sum(x for x, _ in pts) / len(pts)
    cy = sum(y for _, y in pts) / len(pts)
    for x, y in pts:
        assert ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 == pytest.approx(5, abs=0.05)


def test_y_is_flipped():
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10">
    <path d="M0 0 L0 10" stroke="black"/></svg>"""
    (pl,) = laser.svg_polylines(svg)
    # SVG goes down from the top; machine Y goes down too, i.e. from y=0 to y=-10
    assert pl[0][1] > pl[-1][1]


def test_placement_centres_on_the_work_origin_by_default():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), AREA)
    assert laser.bounds(polys) == pytest.approx((-10, -5, 10, 5), abs=0.01)


def test_placement_bottom_left_anchor():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), AREA, "bottom-left")
    assert laser.bounds(polys) == pytest.approx((0, 0, 20, 10), abs=0.01)
    with pytest.raises(LaserError, match="anchor"):
        laser.place_polylines(laser.svg_polylines(SQUARE), AREA, "top")


def test_placement_rotates_and_moves():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), AREA, rot_z=90, scale=2)
    x0, y0, x1, y1 = laser.bounds(polys)
    assert (x1 - x0, y1 - y0) == pytest.approx((20, 40), abs=0.01)
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((0, 0), abs=0.01)


def test_design_larger_than_the_work_area_is_refused():
    with pytest.raises(LaserError, match="larger than the 320 x 350 mm work area"):
        laser.place_polylines(laser.svg_polylines(SQUARE), AREA, scale=20)


def test_vector_gcode_lases_only_while_cutting():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), AREA)
    g = laser.vector_gcode(polys, LaserParams(power_pct=40, speed=600, passes=2))
    lines = g.splitlines()
    assert ";tool: laser" in lines
    assert lines.count("M3 S102") == 2  # one closed path, two passes; 40 % of 255
    on = False
    for line in lines:
        if line.startswith("M3"):
            on = True
        elif line.startswith("M5"):
            on = False
        elif line.startswith("G0 X"):
            assert not on, "travel with the laser on"
        elif line.startswith("G1"):
            assert on, "cut with the laser off"
    assert lines[-2] == "M5"
    for x, y in moves(g, "G1"):
        assert -10.01 <= x <= 10.01 and -5.01 <= y <= 5.01
    assert not any(line.startswith(("M104", "M109", "M140", "M190", "G28")) for line in lines)


def test_vector_gcode_sets_focus_height_when_given():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), AREA)
    assert "G0 Z12.50 F600" in laser.vector_gcode(polys, LaserParams(z=12.5))
    assert " Z" not in laser.vector_gcode(polys, LaserParams())


@pytest.mark.parametrize(
    "kw", [{"power_pct": 120}, {"speed": 0}, {"passes": 0}, {"line_interval": 5}, {"levels": 1}]
)
def test_bad_params_are_refused(kw):
    with pytest.raises(LaserError):
        LaserParams(**kw).check()


def test_empty_or_broken_svg_is_refused():
    with pytest.raises(LaserError, match="no drawable"):
        laser.svg_polylines(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>')
    with pytest.raises(LaserError):
        laser.svg_polylines(b"not xml at all <")


def png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_raster_burns_only_dark_pixels():
    img = Image.new("L", (10, 10), 255)
    for x in range(3, 7):
        for y in range(10):
            img.putpixel((x, y), 0)
    g = laser.raster_gcode(png(img), LaserParams(power_pct=100, line_interval=1), AREA, width_mm=10)
    lines = g.splitlines()
    assert ";mode: raster" in lines
    assert all(line == "M3 S255" for line in lines if line.startswith("M3"))
    burns = [line for line in lines if line.startswith("G1")]
    assert len(burns) == 10  # one burn per scan line
    # burns end at the bar's edges, x = -5 + 3 .. -5 + 7 (the image is centred on the origin)
    ends = sorted({float(re.search(r"X(-?[\d.]+)", b).group(1)) for b in burns})
    assert ends == pytest.approx([-2, 2], abs=0.01)


def test_raster_greyscale_scales_power_and_quantises():
    img = Image.new("L", (4, 1), 255)
    img.putpixel((1, 0), 128)
    img.putpixel((2, 0), 0)
    g = laser.raster_gcode(png(img), LaserParams(power_pct=50, line_interval=1), AREA, width_mm=4)
    assert [line for line in g.splitlines() if line.startswith("M3")] == ["M3 S64", "M3 S128"]
    g2 = laser.raster_gcode(png(img), LaserParams(power_pct=50, line_interval=1, levels=2), AREA, width_mm=4)
    assert {line for line in g2.splitlines() if line.startswith("M3")} == {"M3 S128"}


def test_raster_transparent_is_blank_and_lines_alternate():
    img = Image.new("RGBA", (4, 2), (0, 0, 0, 0))
    for x in range(4):
        img.putpixel((x, 0), (0, 0, 0, 255))
        img.putpixel((x, 1), (0, 0, 0, 255))
    g = laser.raster_gcode(png(img), LaserParams(line_interval=1), AREA, width_mm=4)
    starts = moves(g, "G0")
    assert starts[0][0] == pytest.approx(-2) and starts[1][0] == pytest.approx(2)


def test_raster_larger_than_the_work_area_is_refused():
    img = Image.new("L", (10, 10), 0)
    with pytest.raises(LaserError, match="larger than"):
        laser.raster_gcode(png(img), LaserParams(line_interval=1), AREA, width_mm=400)


# ---------------------------------------------------------------- API
from dataclasses import replace  # noqa: E402
from pathlib import Path  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from uckslice.main import create_app  # noqa: E402

PROFILES = Path(__file__).resolve().parents[2] / "profiles"


@pytest.fixture
def rc(settings, tmp_path):
    with TestClient(create_app(replace(settings, profiles_dir=PROFILES, profiles_override_dir=tmp_path / "ovr"))) as c:
        yield c


def upload(rc, name, data):
    r = rc.post("/api/models", files={"file": (name, data)})
    assert r.status_code == 201, r.text
    return r.json()


def test_presets_and_printer_tools(rc):
    p = rc.get("/api/laser/presets").json()
    assert p["status"] == "unverified" and {x["laser_w"] for x in p["presets"]} == {10, 1.6}
    assert all(x["mode"] in ("vector", "raster") for x in p["presets"])
    pr = {x["id"]: x for x in rc.get("/api/printers").json()}
    assert pr["a350"]["tools"] == ["fdm", "laser", "cnc"] and pr["a350"]["laser"]["area"] == {"x": 320, "y": 350}
    assert pr["ender5"]["tools"] == ["fdm"]


def test_designs_in_the_catalog_and_not_sliced(rc):
    svg = upload(rc, "logo.svg", SQUARE)
    img = upload(rc, "photo.png", png(Image.new("L", (8, 8), 0)))
    assert (svg["kind"], img["kind"]) == ("vector", "raster")
    assert upload(rc, "part.stl", b"solid x\nendsolid x\n")["kind"] == "mesh"
    r = rc.post("/api/jobs", data={"printer": "a350", "nozzle": "0.4", "filament": "PLA", "model_id": str(svg["id"])})
    assert r.status_code == 422 and "laser design" in r.text
    r = rc.post("/api/jobs", data={"printer": "a350", "nozzle": "0.4", "filament": "PLA"},
                files={"model": ("x.svg", SQUARE)})
    assert r.status_code == 422 and "laser design" in r.text


def test_laser_preview_and_errors(rc):
    m = upload(rc, "logo.svg", SQUARE)
    r = rc.post("/api/laser/preview", json={"model_id": m["id"], "printer": "a350", "preset": "10w-wood-line-engrave"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["mode"] == "vector" and p["size_mm"] == pytest.approx([20, 10], abs=0.01)
    assert p["bounds"] == pytest.approx([-10, -5, 10, 5], abs=0.01) and p["area"] == [320, 350]
    assert p["params"]["power_pct"] == 40 and p["params"]["speed"] == 1500
    assert all(s[4] == pytest.approx(102 / 255, abs=1e-3) for s in p["segments"]) and p["burn_mm"] == pytest.approx(60)
    assert p["estimated_s"] > 0
    # overrides and the bottom-left anchor
    p = rc.post("/api/laser/preview", json={"model_id": m["id"], "printer": "a350", "power_pct": 100,
                                            "anchor": "bottom-left"}).json()
    assert p["bounds"] == pytest.approx([0, 0, 20, 10], abs=0.01) and p["params"]["power_pct"] == 100
    bad = [({"printer": "ender5"}, "no laser toolhead"), ({"preset": "nope"}, "unknown laser preset"),
           ({"preset": "10w-wood-image-engrave"}, "for raster designs"), ({"scale": 30}, "larger than"),
           ({"power_pct": 150}, "")]
    for extra, msg in bad:
        r = rc.post("/api/laser/preview", json={"model_id": m["id"], "printer": "a350", **extra})
        assert r.status_code == 422 and msg in r.text, (extra, r.text)
    stl = upload(rc, "part.stl", b"solid x\nendsolid x\n")
    r = rc.post("/api/laser/preview", json={"model_id": stl["id"], "printer": "a350"})
    assert r.status_code == 422 and "3D model" in r.text


def test_raster_width_from_dpi(rc):
    buf = io.BytesIO()
    Image.new("L", (300, 150), 0).save(buf, "PNG", dpi=(300, 300))  # 1 x 0.5 inch
    m = upload(rc, "badge.png", buf.getvalue())
    p = rc.post("/api/laser/preview", json={"model_id": m["id"], "printer": "a350", "line_interval": 0.2}).json()
    assert p["mode"] == "raster" and p["size_mm"] == pytest.approx([25.4, 12.7], abs=0.3)
    p = rc.post("/api/laser/preview", json={"model_id": m["id"], "printer": "a350", "line_interval": 0.2,
                                            "width_mm": 50}).json()
    assert p["size_mm"][0] == pytest.approx(50, abs=0.3)


def test_laser_job_is_a_version_and_sends_with_laser_requirements(rc, uckprint):
    m = upload(rc, "logo.svg", SQUARE)
    r = rc.post("/api/laser/jobs", json={"model_id": m["id"], "printer": "a350", "preset": "10w-plywood-3mm-cut"})
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["status"] == "done" and j["tool"] == "laser" and j["model_id"] == m["id"]
    assert j["laser"]["preset"]["id"] == "10w-plywood-3mm-cut" and j["laser"]["laser_w"] == 10
    assert j["laser"]["params"]["passes"] == 2 and j["gcode_meta"]["size_mm"] == pytest.approx([20, 10], abs=0.01)
    g = rc.get(f"/api/jobs/{j['id']}/gcode").text
    assert ";tool: laser" in g and g.count(";pass ") == 2 and "M104" not in g
    detail = rc.get(f"/api/models/{m['id']}").json()
    assert detail["versions"] == 1 and detail["gcode_versions"][0]["job_id"] == j["id"]
    # the Ender has no laser
    assert rc.post(f"/api/jobs/{j['id']}/resend", json={"printer": "ender5"}).status_code == 422
    r = rc.post(f"/api/jobs/{j['id']}/send")
    assert r.status_code == 202, r.text
    from tests.test_all import wait_sent
    assert wait_sent(rc, j["id"])["send_status"] == "sent"
    (sent,) = uckprint.jobs.values()
    assert sent["spec"]["hold"] is True and sent["requirements"] == {"tool": "laser", "laser_w": 10}
    # without a preset nothing names the module: no laser_w
    j2 = rc.post("/api/laser/jobs", json={"model_id": m["id"], "printer": "a350", "power_pct": 30}).json()
    assert j2["laser"]["laser_w"] is None


def test_mcp_laser_tools(rc):
    from tests.test_mcp import call
    from mcp.server.mcpserver.exceptions import ToolError
    m = upload(rc, "logo.svg", SQUARE)
    assert call(rc.app, "list_laser_presets")["status"] == "unverified"
    j = call(rc.app, "create_laser_job", model_id=m["id"], printer="a350", preset="10w-wood-line-engrave",
             anchor="bottom-left")
    assert j["tool"] == "laser" and j["laser"]["anchor"] == "bottom-left"
    with pytest.raises(ToolError, match="no laser toolhead"):
        call(rc.app, "create_laser_job", model_id=m["id"], printer="ender5")
    with pytest.raises(ToolError, match="laser design"):
        call(rc.app, "submit_slice_job", printer="a350", nozzle="0.4", filament="pla", brick_layers=False,
             model_id=m["id"])
