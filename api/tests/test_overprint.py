"""Overprinting prototype: toolhead collision checks against a part already on the bed (docs/overprint.md)."""
import math
import re

import numpy as np
import pytest

from uckslice import overprint as op

RES = 0.5
FLOOR = 5.0  # valley floor, mm above the bed
FILM = 0.6  # overlay thickness: water/roads printed on top of the land
RIVER = (21.5, 23.0)  # 1.5 mm wide, its bank 1.5 mm from the foot of the ridge
LAKE = (90.0, 130.0)  # 40 mm wide, 60+ mm from the ridge


def terrain(X, Y):
    """A flat valley floor with a steep ridge (63 degrees, 25 mm high) on its west side."""
    ridge = np.clip(FLOOR + 2.0 * (20.0 - X), FLOOR, 25.0)
    return np.where(X < 20.0, ridge, FLOOR) + 0 * Y


@pytest.fixture(scope="module")
def base():
    return op.HeightMap.from_function(terrain, 0, 0, 160, 60, RES)


def overlay_bottom(base, x0, x1):
    """The underside of an overlay strip lying on the valley floor (NaN elsewhere)."""
    X = base.xs()[None, :] + 0 * base.ys()[:, None]
    return base.like(np.where((X >= x0) & (X <= x1), FLOOR, np.nan))


NO_DUCT = op.ENDER5_MICROSWISS_NG.without("duct")


@pytest.fixture(scope="module")
def env_no_duct(base):
    return op.envelope(base, NO_DUCT)


@pytest.fixture(scope="module")
def env_full(base):
    return op.envelope(base, op.ENDER5_MICROSWISS_NG)


# ---------------------------------------------------------------- the valley: river collides, lake does not
def test_river_next_to_ridge_hits_the_heater_block(base, env_no_duct):
    rep = op.check_overlay_mesh(env_no_duct, overlay_bottom(base, *RIVER), first_layer=0.2)
    assert not rep.ok
    assert rep.regions[0].culprit == "heater_block"
    r = rep.regions[0]
    assert RIVER[0] - 1 <= r.x_min and r.x_max <= RIVER[1] + 1  # reported where the river is
    # from the river's west bank (x 21.5) the block reaches 11 mm, to the ridge at x 10.5 (24 mm high); its underside
    # is 4.5 mm above a tip at 5.2 mm
    assert rep.min_clearance == pytest.approx(FLOOR + 0.2 + 4.5 - 24.0, abs=0.01)
    assert "heater_block hits the part" in rep.summary()


def test_wide_lake_clears_the_whole_toolhead(base, env_full):
    rep = op.check_overlay_mesh(env_full, overlay_bottom(base, *LAKE), first_layer=0.2)
    assert rep.ok, rep.summary()
    assert rep.min_clearance == pytest.approx(0.2, abs=0.05)  # only the floor under the nozzle is close
    assert rep.summary().startswith("OK")


def test_what_hits_first_and_how_far_is_enough(base, env_full):
    # at the river the duct (4 mm up, 25 mm out) needs the most room
    rep = op.check_overlay_mesh(env_full, overlay_bottom(base, *RIVER))
    assert not rep.ok and rep.regions[0].culprit == "duct"
    # further out the carriage (15 mm up, 35 mm out) still reaches the ridge: it clears 25 mm only beyond x 47.4
    near = op.check_overlay_mesh(env_full, overlay_bottom(base, 45.0, 60.0))
    assert not near.ok and near.regions[0].culprit == "carriage"
    assert op.check_overlay_mesh(env_full, overlay_bottom(base, 48.0, 60.0)).ok


# ---------------------------------------------------------------- the same from G-code
def strip_gcode(x0, x1, z, step=0.45):
    """A zig-zag fill of a strip, as a slicer would write it (relative E)."""
    lines = ["G90", "M83", f"G1 Z{z + 2:.2f} F600", f"G1 X{x0 + 0.25:.3f} Y5 F6000", f"G1 Z{z:.2f}"]
    x, up = x0 + 0.25, True
    while x <= x1 - 0.25 + 1e-9:
        lines.append(f"G1 X{x:.3f} Y{55 if up else 5} E2.0 F1800")
        x += step
        if x <= x1 - 0.25 + 1e-9:
            lines.append(f"G1 X{x:.3f} E0.02")
        up = not up
    return "\n".join(lines) + "\n"


def test_gcode_river_collides_lake_does_not(env_no_duct, env_full):
    river = op.check_gcode(env_no_duct, strip_gcode(*RIVER, FLOOR + 0.2))
    assert not river.ok and river.regions[0].culprit == "heater_block"
    assert river.regions[0].lines[0] >= 6  # points at the extrusion lines
    lake = op.check_gcode(env_full, strip_gcode(*LAKE, FLOOR + 0.2))
    assert lake.ok, lake.summary()


def test_travel_through_the_ridge_is_lifted(env_full):
    gcode = "G90\nM83\nG1 X100 Y30 Z5.2 F6000\nG1 X5 Y30 F6000\nG1 X100 Y30\n"
    rep = op.check_gcode(env_full, gcode)
    assert rep.ok and rep.travel_regions  # travels are not fatal, but reported
    lines, lifted, pos = op.lift_travels(gcode.splitlines(), env_full, [100.0, 30.0, 5.2])
    assert lifted == 2 and pos == [100.0, 30.0, 5.2]
    after = op.check_gcode(env_full, "\n".join(lines))
    assert not after.travel_regions
    assert any("lift over the part" in ln for ln in lines)


def test_parse_gcode_modes_and_arcs():
    moves = op.parse_gcode("G90\nM82\nG92 E0\nG1 X0 Y0 Z1\nG1 X10 E1\nG1 X10 Y10 E1\nT1\nG91\nG1 X-10 E0.5\n"
                           "G90\nG2 X0 Y0 I0 J-5 E2\n")
    # the first move only sets the position (unknown before it); absolute E: the second E1 extrudes nothing
    assert [m.extruding for m in moves[:2]] == [True, False]
    assert moves[2].x1 == 0 and moves[2].tool == 1 and moves[2].e == pytest.approx(-0.5)
    arc = [m for m in moves if m.line == 11]
    assert len(arc) > 10 and all(m.tool == 1 for m in arc)
    assert max(m.x1 for m in arc) > 4.9  # clockwise from (0, 10) round (0, 5) to (0, 0): through (5, 5)


# ---------------------------------------------------------------- the machinery
def test_window_max_matches_brute_force():
    rng = np.random.default_rng(1)
    a = rng.normal(size=(5, 37))
    for lo, hi in [(-3, 2), (0, 0), (1, 6), (-7, -2), (-40, 40)]:
        want = np.array([[max([a[j, i + d] for d in range(lo, hi + 1) if 0 <= i + d < 37], default=-np.inf)
                          for i in range(37)] for j in range(5)])
        assert np.array_equal(op._window_max(a, lo, hi, axis=1), want)


def test_envelope_is_conservative_and_tight():
    """Against a brute-force placement of the exact toolhead at cell centres: never below it, and no more than a
    toolhead grown by 2.5 cells would need (the cone is taken in steps of one cell, each at its lowest point)."""
    rng = np.random.default_rng(2)
    hm = op.HeightMap(np.round(rng.uniform(0, 8, size=(40, 44)), 1), 0.0, 0.0, 0.5)
    th = op.Toolhead("t", (op.Solid("cone", 0.0, "cone", r0=0.5, r1=2.0, z_top=1.5),
                           op.Solid("block", 3.0, "box", -3.0, 4.0, -2.0, 2.5)))
    env = op.envelope(hm, th)

    def underside(dx, dy, grow):
        r = math.hypot(dx, dy) - grow
        u = []
        if r <= 2.0:
            u.append(0.0 if r <= 0.5 else (r - 0.5) / 1.5 * 1.5)
        if -3.0 - grow <= dx <= 4.0 + grow and -2.0 - grow <= dy <= 2.5 + grow:
            u.append(3.0)
        return min(u) if u else None

    ys, xs = np.mgrid[0:40, 0:44]
    for j, i in [(20, 22), (3, 5), (0, 0), (39, 43), (12, 30)]:
        exact, loose = -np.inf, -np.inf
        for jj in range(-12, 13):
            for ii in range(-12, 13):
                h = hm.z[j + jj, i + ii] if 0 <= j + jj < 40 and 0 <= i + ii < 44 else 0.0
                u = underside(ii * 0.5, jj * 0.5, 0.0)
                if u is not None:
                    exact = max(exact, h - u)
                u = underside(ii * 0.5, jj * 0.5, 1.25)
                if u is not None:
                    loose = max(loose, h - u)
        need = env.at(i * 0.5, j * 0.5)[0]
        assert exact - 1e-9 <= need <= loose + 1e-9, (j, i, exact, need, loose)


def test_mesh_rasterisation_round_trip(base):
    small = op.HeightMap.from_function(terrain, 0, 0, 40, 20, RES)
    tris = op.heightfield_solid(small)
    top = op.HeightMap.from_triangles(tris, RES, "top", frame=small)
    inner = np.s_[1:-1, 1:-1]
    assert np.allclose(top.z[inner], small.z[inner], atol=1e-4)
    # an overlay strip lying on the floor: its underside is the floor, NaN around it
    X = small.xs()[None, :] + 0 * small.ys()[:, None]
    mask = (X >= 25) & (X <= 30)
    strip = op.heightfield_solid(small.like(np.full(small.shape, FLOOR + FILM)), mask, bottom=FLOOR)
    bot = op.HeightMap.from_triangles(strip, RES, "bottom", frame=small)
    inside = (X > 25.4) & (X < 29.6)
    assert np.allclose(bot.z[inside], FLOOR) and np.isnan(bot.z[X < 24]).all()


def test_toolhead_overrides():
    th = op.ENDER5_MICROSWISS_NG.with_solid("duct", z=6.5, measured=True)
    assert th.solid("duct").z == 6.5 and th.solid("duct").measured
    assert op.ENDER5_MICROSWISS_NG.solid("duct").z == 4.0  # defaults untouched
    assert th.gap() == 4.5  # now the heater block is lowest
    assert "duct" not in [s.name for s in th.without("duct").solids]
    with pytest.raises(KeyError):
        th.with_solid("nope", z=1)


def test_swaps_per_layer_for_a_terrain_tile():
    zs = op.layer_heights(20.0)
    land = op.presence(np.zeros(4), np.array([10.0, 20.0, 15.0, 3.0]), zs)
    water = op.presence(np.array([3.0]), np.array([3.6]), zs)
    road = op.presence(np.array([3.0, 10.0, 15.0]), np.array([3.8, 10.8, 15.8]), zs)
    assert land.sum() == 100 and water.sum() == 3 and road.sum() == 12
    swaps = op.per_layer_swaps({"land": land, "water": water, "road": road})
    # 3 layers with all three colours, 9 with land + road: at least one swap each, about two per mixed layer
    assert 12 <= swaps <= 2 * 12 + 1
    assert op.per_layer_swaps({"land": land}) == 0


def test_printed_height_and_shift_z():
    assert op.printed_height(3.0) == pytest.approx(3.0)
    assert op.printed_height(3.05) == pytest.approx(3.0)
    assert op.printed_height(3.15) == pytest.approx(3.2)
    out = op.shift_z("G1 Z0.2 F600\nG1 X1 Y1 E.1 ; Z in a comment\nG0 X2 Z.4\n", 3.0)
    assert out.splitlines() == ["G1 Z3.200 F600", "G1 X1 Y1 E.1 ; Z in a comment", "G0 X2 Z3.400"]


# ---------------------------------------------------------------- one slice, two colour phases
ORCA_LIKE = """; HEADER
G90
M83
M104 S215
;_FORCE_RESUME_FAN_SPEED
T0
; filament start gcode
;LAYER_CHANGE
;Z:5.2
;HEIGHT:0.2
M106 S255
G1 X100 Y5 Z5.2 F6000
G1 X101 Y55 E2 F1800
G1 E-.7 F2400
G1 X101 Y50 E-.3
; filament end gcode
; OVERPRINT_TOOLCHANGE 1
M104 S210 T1 ; preheat T1 time: 30s
T1
; filament start gcode
G1 E-1 F2400
G1 X22 Y5 F6000
G1 E1 F2400
G1 X22 Y55 E2 F1800
G1 E-.7 F2400
G1 X22 Y50 E-.3
;LAYER_CHANGE
;Z:5.4
;HEIGHT:0.2
G1 E-1 F2400
G1 X22.4 Y5 Z5.4 F6000
G1 E1 F2400
G1 X22.4 Y55 E2 F1800
; filament end gcode
; OVERPRINT_TOOLCHANGE 0
T0
; filament start gcode
G1 E-1 F2400
G1 X100 Y5 F6000
G1 E1 F2400
G1 X101.4 Y55 E2 F1800
M106 S0
;TYPE:Custom
; filament end gcode
; end gcode
M104 S0
"""


def test_split_tools_and_phases():
    sl = op.split_tools(ORCA_LIKE)
    assert [(c.tool, c.layer) for c in sl.chunks] == [(0, 0), (1, 0), (1, 1), (0, 1)]
    assert sl.tools() == [0, 1]
    assert sl.footer[0] == "M106 S0" and sl.footer[-1] == "M104 S0"
    valley = op.HeightMap.from_function(terrain, 0, 0, 160, 60, RES)
    text, phases = op.make_phased_program(ORCA_LIKE, NO_DUCT, "ender5", on_bed=valley)
    lines = text.splitlines()
    swap = next(i for i, ln in enumerate(lines) if ln.startswith("FILAMENT_SWAP COLOR="))
    assert lines[swap - 1].startswith("; OVERPRINT_SWAP ") and "M600" not in text
    # all of filament 1 (X 100..101.4), one swap, then all of filament 2 (X 22..22.4)
    before = "\n".join(lines[:swap])
    after = "\n".join(lines[swap:])
    assert "X101.4" in before and "X22" not in before and "X22.4" in after
    assert "T1" not in text and not any(re.fullmatch(r"T\d+", ln) for ln in lines)  # one hotend: no tool numbers
    assert "OVERPRINT_TOOLCHANGE" not in text and "preheat" not in text
    # the tool-change retraction of layer 1's base chunk is undone when its next chunk follows directly
    assert "overprint: already retracted" in before
    # the river (filament 2) sits 1.5 mm from a 63 degree ridge: the first phase is fine, the overlay is not
    assert phases[0].report is None
    assert not phases[1].report.ok
    assert phases[1].report.regions[0].lines[0] > swap  # lines of the finished program


def test_overlay_in_a_vertical_walled_pocket_scrapes_the_nozzle():
    """terrainprint's 'insert' water sits in a pocket with vertical walls. Filled in place, the nozzle's ~1 mm flat
    reaches past the outer wall line (0.45 mm) into the pocket wall: a raised overlay on the surface does not."""
    land = op.HeightMap.from_function(lambda X, Y: FLOOR + 0 * X, 0, 0, 80, 40, 0.25)
    X = land.xs()[None, :] + 0 * land.ys()[:, None]
    pocket = (X >= 30) & (X <= 50)
    land.z = np.where(pocket, FLOOR - 2.0, FLOOR)
    env = op.envelope(land, op.ENDER5_MICROSWISS_NG)
    filled = op.check_overlay_mesh(env, land.like(np.where(pocket, FLOOR - 2.0, np.nan)))
    assert not filled.ok and filled.regions[0].culprit == "nozzle_cone"
    flat = op.HeightMap.from_function(lambda X, Y: FLOOR + 0 * X, 0, 0, 80, 40, 0.25)
    raised = op.check_overlay_mesh(op.envelope(flat, op.ENDER5_MICROSWISS_NG), flat.like(np.where(pocket, FLOOR, np.nan)))
    assert raised.ok
