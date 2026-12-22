import io
import re

import pytest
from PIL import Image

from uckslice import laser
from uckslice.laser import LaserError, LaserParams

BED = (320.0, 340.0)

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


def test_placement_centres_on_the_bed_by_default():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), BED)
    x0, y0, x1, y1 = laser.bounds(polys)
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((160, 170), abs=0.01)


def test_placement_rotates_and_moves():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), BED, x=50, y=60, rot_z=90)
    x0, y0, x1, y1 = laser.bounds(polys)
    assert (x1 - x0, y1 - y0) == pytest.approx((10, 20), abs=0.01)
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((50, 60), abs=0.01)


def test_placement_off_the_bed_is_refused():
    with pytest.raises(LaserError, match="doesn't fit"):
        laser.place_polylines(laser.svg_polylines(SQUARE), BED, x=5, y=5)


def test_vector_gcode_lases_only_while_cutting():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), BED)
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
        assert 150 - 0.01 <= x <= 170 + 0.01 and 165 - 0.01 <= y <= 175 + 0.01
    assert not any(line.startswith(("M104", "M109", "M140", "M190", "G28")) for line in lines)


def test_vector_gcode_sets_focus_height_when_given():
    polys = laser.place_polylines(laser.svg_polylines(SQUARE), BED)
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
    g = laser.raster_gcode(png(img), LaserParams(power_pct=100, line_interval=1), BED, width_mm=10)
    lines = g.splitlines()
    assert ";mode: raster" in lines
    assert all(line == "M3 S255" for line in lines if line.startswith("M3"))
    burns = [line for line in lines if line.startswith("G1")]
    assert len(burns) == 10  # one burn per scan line
    # burns end at the bar's edges, x = 155 + 3 .. 155 + 7
    ends = sorted({float(re.search(r"X([\d.]+)", b).group(1)) for b in burns})
    assert ends == pytest.approx([158, 162], abs=0.01)


def test_raster_greyscale_scales_power_and_quantises():
    img = Image.new("L", (4, 1), 255)
    img.putpixel((1, 0), 128)
    img.putpixel((2, 0), 0)
    g = laser.raster_gcode(png(img), LaserParams(power_pct=50, line_interval=1), BED, width_mm=4)
    assert [line for line in g.splitlines() if line.startswith("M3")] == ["M3 S64", "M3 S128"]
    g2 = laser.raster_gcode(png(img), LaserParams(power_pct=50, line_interval=1, levels=2), BED, width_mm=4)
    assert {line for line in g2.splitlines() if line.startswith("M3")} == {"M3 S128"}


def test_raster_transparent_is_blank_and_lines_alternate():
    img = Image.new("RGBA", (4, 2), (0, 0, 0, 0))
    for x in range(4):
        img.putpixel((x, 0), (0, 0, 0, 255))
        img.putpixel((x, 1), (0, 0, 0, 255))
    g = laser.raster_gcode(png(img), LaserParams(line_interval=1), BED, width_mm=4)
    starts = moves(g, "G0")
    assert starts[0][0] == pytest.approx(158) and starts[1][0] == pytest.approx(162)


def test_raster_off_the_bed_is_refused():
    img = Image.new("L", (10, 10), 0)
    with pytest.raises(LaserError, match="doesn't fit"):
        laser.raster_gcode(png(img), LaserParams(line_interval=1), BED, width_mm=400)
