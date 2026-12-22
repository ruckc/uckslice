"""Calibration benchmarks: generated test models plus a sweep that uckslice applies to the sliced G-code.

Each benchmark makes a closed mesh (binary STL) centered on the origin (the slicer places it: the bed's center, or
where the plate put it, turned about Z), a set of per-job overrides for the
slicer, and a list of *sections*: which part of the print got which value (a block of the temperature tower, a flow
pad, a peg). OrcaSlicer's own calibration tests vary values in its GUI, which the CLI can't do, so uckslice applies the
sweep itself after slicing (`postprocess`): it inserts M104/M900 at section boundaries (found from Orca's
`;LAYER_CHANGE` / `;Z:` markers), rewrites retraction lengths, or scales extrusion per flow pad. That needs relative E
(the base machine profile sets `use_relative_e_distances`). See docs/calibration.md.
"""
from __future__ import annotations

import math
import os
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path


class BenchmarkError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message, self.status = message, status


# --- meshes ---------------------------------------------------------------------------------------------------------
Vec = tuple[float, float, float]
Tri = tuple[Vec, Vec, Vec]


def _area2(poly) -> float:
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]))


def _cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _in_tri(p, a, b, c) -> bool:
    d1, d2, d3 = _cross(a, b, p), _cross(b, c, p), _cross(c, a, p)
    return min(d1, d2, d3) >= -1e-12  # inside or on an edge (all three triangles are CCW)


def _clean(poly):
    """Drop repeated and collinear vertices (ear clipping can't remove a straight-angle vertex)."""
    pts = [p for i, p in enumerate(poly) if p != poly[i - 1]]
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            if abs(_cross(pts[i - 1], pts[i], pts[(i + 1) % len(pts)])) < 1e-12:
                pts.pop(i)
                changed = True
                break
    return pts


def triangulate(poly) -> list[tuple[int, int, int]]:
    """Ear clipping of a simple polygon (no holes); returns CCW index triples into the cleaned, CCW polygon."""
    idx = list(range(len(poly)))
    tris = []
    while len(idx) > 3:
        for k in range(len(idx)):
            a, b, c = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            pa, pb, pc = poly[a], poly[b], poly[c]
            if _cross(pa, pb, pc) <= 1e-12:
                continue  # reflex
            if any(_in_tri(poly[j], pa, pb, pc) for j in idx if j not in (a, b, c)):
                continue
            tris.append((a, b, c))
            idx.pop(k)
            break
        else:
            raise BenchmarkError("cannot triangulate the model outline", 500)
    tris.append(tuple(idx))
    return tris


def prism(poly, z0: float, z1: float) -> list[Tri]:
    """Extrude a simple polygon in the XY plane from z0 to z1 (outward-facing triangles)."""
    poly = _clean([tuple(map(float, p)) for p in poly])
    if _area2(poly) < 0:
        poly.reverse()
    out: list[Tri] = []
    for a, b, c in triangulate(poly):
        A, B, C = poly[a], poly[b], poly[c]
        out.append(((*A, z1), (*B, z1), (*C, z1)))
        out.append(((*A, z0), (*C, z0), (*B, z0)))
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        out.append(((x0, y0, z0), (x1, y1, z0), (x1, y1, z1)))
        out.append(((x0, y0, z0), (x1, y1, z1), (x0, y0, z1)))
    return out


def box(x0, y0, z0, x1, y1, z1) -> list[Tri]:
    return prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1)


def xz_prism(profile, y0: float, y1: float) -> list[Tri]:
    """Extrude a profile drawn in the XZ plane along Y (swapping axes mirrors, so each triangle is reversed)."""
    return [((a[0], a[2], a[1]), (c[0], c[2], c[1]), (b[0], b[2], b[1])) for a, b, c in prism(profile, y0, y1)]


def square_ring(cx, cy, inner: float, outer: float, z0: float, z1: float) -> list[Tri]:
    """A square frame (outer square minus a centered inner square), built directly so it stays one closed shell."""
    o, i = outer / 2, inner / 2
    O = [(cx - o, cy - o), (cx + o, cy - o), (cx + o, cy + o), (cx - o, cy + o)]
    I = [(cx - i, cy - i), (cx + i, cy - i), (cx + i, cy + i), (cx - i, cy + i)]
    out: list[Tri] = []
    for k in range(4):
        n = (k + 1) % 4
        o0, o1, i0, i1 = O[k], O[n], I[k], I[n]
        out += [((*o0, z1), (*o1, z1), (*i1, z1)), ((*o0, z1), (*i1, z1), (*i0, z1))]      # top
        out += [((*o0, z0), (*i1, z0), (*o1, z0)), ((*o0, z0), (*i0, z0), (*i1, z0))]      # bottom
        out += [((*o0, z0), (*o1, z0), (*o1, z1)), ((*o0, z0), (*o1, z1), (*o0, z1))]      # outer wall
        out += [((*i0, z0), (*i1, z1), (*i1, z0)), ((*i0, z0), (*i0, z1), (*i1, z1))]      # inner wall
    return out


def stl(tris: list[Tri], name: str = "uckslice benchmark") -> bytes:
    head = name.encode()[:80].ljust(80, b" ")
    parts = [head, struct.pack("<I", len(tris))]
    for a, b, c in tris:
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
        ln = math.sqrt(sum(x * x for x in n)) or 1.0
        parts.append(struct.pack("<12fH", *(x / ln for x in n), *a, *b, *c, 0))
    return b"".join(parts)


def shift(tris: list[Tri], dx: float, dy: float) -> list[Tri]:
    return [tuple((p[0] + dx, p[1] + dy, p[2]) for p in t) for t in tris]


def footprint(tris: list[Tri]) -> tuple[float, float, float, float]:
    xs = [p[0] for t in tris for p in t]
    ys = [p[1] for t in tris for p in t]
    return min(xs), min(ys), max(xs), max(ys)


def centered(tris: list[Tri]) -> list[Tri]:
    """The mesh with its XY footprint centered on the origin: printer-neutral, so one catalog model serves every bed."""
    x0, y0, x1, y1 = footprint(tris)
    return shift(tris, -(x0 + x1) / 2, -(y0 + y1) / 2)


def place(tris: list[Tri], bed: dict, x: float | None = None, y: float | None = None, rot_z: float = 0) -> list[Tri]:
    """Turn an origin-centered mesh `rot_z` degrees about Z (counter-clockwise seen from above) and center its footprint
    at (x, y) in bed coordinates (default: the bed's center). Tilting is not offered: sections are by height."""
    a = math.radians(rot_z)
    c, s = math.cos(a), math.sin(a)
    tris = centered([tuple((p[0] * c - p[1] * s, p[0] * s + p[1] * c, p[2]) for p in t) for t in tris])
    x = bed["x"] / 2 if x is None else x
    y = bed["y"] / 2 if y is None else y
    out = shift(tris, x, y)
    x0, y0, x1, y1 = footprint(out)
    if x0 < -0.5 or y0 < -0.5 or x1 > bed["x"] + 0.5 or y1 > bed["y"] + 0.5:
        raise BenchmarkError(f"the model ({x1 - x0:.0f} x {y1 - y0:.0f} mm) doesn't fit on the bed there: move or turn "
                             "it, or use fewer sections")
    return out


# --- benchmarks -----------------------------------------------------------------------------------------------------
@dataclass
class Param:
    key: str
    label: str
    unit: str
    min: float
    max: float
    step: float  # input granularity


@dataclass
class Plan:
    """What one benchmark run is: the model, the slicer overrides, the sections and the G-code edit."""
    model_name: str
    filename: str
    mesh: list[Tri]
    overrides: dict
    sections: list[dict]  # {label, value, where}
    post: dict = field(default_factory=dict)  # {kind: z|retract|flow, ...}; empty = nothing to edit

    def record(self, key: str, params: dict, unit: str) -> dict:
        return {"key": key, "params": params, "unit": unit, "sections": self.sections, "post": self.post}


def sweep(start: float, end: float, step: float, limit: int = 20) -> list[float]:
    if step <= 0:
        raise BenchmarkError("step must be positive")
    n = int(round(abs(end - start) / step)) + 1
    if n < 2 or n > limit:
        raise BenchmarkError(f"the range gives {n} values; use 2 to {limit}")
    sign = 1 if end >= start else -1
    return [round(start + sign * i * step, 4) for i in range(n)]


def fmt(v: float) -> str:
    return f"{v:g}"


TEMPS = {"pla": (225, 195), "petg": (255, 225), "abs": (260, 230), "asa": (265, 235)}


class Benchmark:
    key = ""
    name = ""
    unit = ""
    summary = ""
    how_to_read = ""
    note = ""  # firmware requirements etc.
    movable = True  # the plate may move it and turn it about Z
    params: list[Param] = []

    def defaults(self, printer: dict, nozzle: str, filament: str) -> dict:
        return {}

    def plan(self, p: dict, printer: dict, nozzle: str, filament: str) -> Plan:
        raise NotImplementedError

    def available(self) -> bool:
        return True

    def info(self, printer: dict, nozzle: str, filament: str) -> dict:
        return {"key": self.key, "name": self.name, "unit": self.unit, "summary": self.summary,
                "how_to_read": self.how_to_read, "note": self.note or None,
                "params": [vars(x) for x in self.params], "defaults": self.defaults(printer, nozzle, filament),
                "movable": self.movable}


def _range_params(unit, lo, hi, step):
    return [Param("start", "Start", unit, lo, hi, step), Param("end", "End", unit, lo, hi, step),
            Param("step", "Step", unit, step, hi - lo, step)]


# The catalog's printer-neutral models are generated for this; runs use the chosen printer (the first layer follows
# its bed).
REFERENCE_PRINTER = {"id": None, "name": "reference", "bed": {"x": 220.0, "y": 220.0}}


class FirstLayer(Benchmark):
    key, name = "first_layer", "First layer"
    movable = False  # its squares span the bed: always at the bed's center, not turned
    summary = "Five single-layer squares (four corners and the center) to check bed leveling and Z offset."
    how_to_read = ("Each square should be one smooth sheet: lines fused with no gaps (too high) and no ridges or "
                   "transparent scraping (too low). Compare corners to find leveling differences; note which square "
                   "looked off.")

    def plan(self, p, printer, nozzle, filament):
        bed = printer["bed"]
        h = round(float(nozzle) / 2, 2)
        s, inset = 30.0, 25.0
        spots = {"front left": (inset, inset), "front right": (bed["x"] - inset - s, inset),
                 "back left": (inset, bed["y"] - inset - s), "back right": (bed["x"] - inset - s, bed["y"] - inset - s),
                 "center": ((bed["x"] - s) / 2, (bed["y"] - s) / 2)}
        mesh = centered([t for x, y in spots.values() for t in box(x, y, 0, x + s, y + s, h)])  # spans this bed
        pid = printer.get("id")
        return Plan(f"First layer: {printer['name']} ({h} mm)" if pid else "First layer",
                    f"first-layer-{pid}-{h}.stl" if pid else "first-layer.stl", mesh,
                    {"initial_layer_print_height": fmt(h), "skirt_loops": "1", "brim_type": "no_brim"},
                    [{"label": k, "value": None, "where": f"{k} square"} for k in spots])


class TempTower(Benchmark):
    key, name, unit = "temp_tower", "Temperature tower", "°C"
    summary = "A tower of 10 mm blocks, each printed at a different nozzle temperature."
    how_to_read = ("Pick the block with the best overhang (the slanted side), the least stringing and good layer "
                   "bonding. The bottom block is the start temperature; a groove marks each block boundary.")
    params = _range_params("°C", 150, 320, 5)
    BLOCK = 10.0

    def defaults(self, printer, nozzle, filament):
        hi, lo = TEMPS.get(filament, (230, 200))
        return {"start": hi, "end": lo, "step": 5}

    def plan(self, p, printer, nozzle, filament):
        temps = sweep(p["start"], p["end"], p["step"], 15)
        n, B = len(temps), self.BLOCK
        right = []
        for i in range(n):
            z = i * B
            right += [(30, z), (30, z + 2), (38, z + B)]
        left = [(0, n * B)]
        for i in range(n - 1, 0, -1):
            z = i * B
            left += [(0, z + 0.4), (0.8, z + 0.4), (0.8, z - 0.4), (0, z - 0.4)]
        profile = [(0, 0)] + right + left
        mesh = centered(xz_prism(profile, 0, 10))
        sections = [{"label": f"{fmt(t)} °C", "value": t, "where": f"block {i + 1} from the bottom "
                     f"(z {fmt(i * B)}–{fmt((i + 1) * B)} mm)"} for i, t in enumerate(temps)]
        start = fmt(temps[0])
        return Plan(f"Temperature tower ({n} blocks)", f"temp-tower-{n}.stl", mesh,
                    {"nozzle_temperature": [start], "nozzle_temperature_initial_layer": [start]}, sections,
                    {"kind": "z", "height": B, "values": temps, "command": "M104 S{v} ; uckslice temp tower"})


class Retraction(Benchmark):
    key, name, unit = "retraction", "Retraction", "mm"
    summary = "Two pillars; the retraction length changes every 2 mm of height. Travel between them shows stringing."
    how_to_read = ("Find the lowest section with no strings between the pillars (and no gaps or blobs where the "
                   "nozzle starts again). That retraction length is the pick; more only adds wear and gaps.")
    params = _range_params("mm", 0, 8, 0.1)
    SECTION = 2.0

    def defaults(self, printer, nozzle, filament):
        return {"start": 0.2, "end": 2.0, "step": 0.2}

    def plan(self, p, printer, nozzle, filament):
        lens = sweep(p["start"], p["end"], p["step"], 20)
        if min(lens) < 0:
            raise BenchmarkError("retraction length can't be negative")
        H, S = len(lens) * self.SECTION, self.SECTION
        mesh = centered(box(0, 0, 0, 6, 6, H) + box(44, 0, 0, 50, 6, H))
        sections = [{"label": f"{fmt(v)} mm", "value": v,
                     "where": f"z {fmt(i * S)}–{fmt((i + 1) * S)} mm"} for i, v in enumerate(lens)]
        return Plan(f"Retraction pillars ({len(lens)} sections)", f"retraction-{len(lens)}.stl", mesh,
                    {"wipe": ["0"], "retract_when_changing_layer": ["0"]}, sections,
                    {"kind": "retract", "height": S, "values": lens})


class PressureAdvance(Benchmark):
    key, name, unit = "pressure_advance", "Pressure advance", "K"
    summary = "A hollow square tower; the linear advance K value changes every 2 mm."
    how_to_read = ("Look at the corners: too low K bulges them, too high rounds them off or leaves gaps after the "
                   "corner. Pick the section with the sharpest corners and even walls.")
    note = "Needs Marlin with LIN_ADVANCE enabled; without it the printer ignores M900 and every section looks the same."
    params = _range_params("K", 0, 2, 0.001)
    SECTION = 2.0

    def defaults(self, printer, nozzle, filament):
        return {"start": 0, "end": 0.1, "step": 0.01}

    def plan(self, p, printer, nozzle, filament):
        ks = sweep(p["start"], p["end"], p["step"], 20)
        H, S = len(ks) * self.SECTION, self.SECTION
        mesh = centered(box(0, 0, 0, 60, 60, H))
        sections = [{"label": f"K {fmt(k)}", "value": k,
                     "where": f"z {fmt(i * S)}–{fmt((i + 1) * S)} mm"} for i, k in enumerate(ks)]
        return Plan(f"Pressure advance tower ({len(ks)} sections)", f"pa-tower-{len(ks)}.stl", mesh,
                    {"enable_pressure_advance": ["0"], "wall_loops": "1", "sparse_infill_density": "0%",
                     "top_shell_layers": "0", "bottom_shell_layers": "1", "seam_position": "aligned"}, sections,
                    {"kind": "z", "height": S, "values": ks, "command": "M900 K{v} ; uckslice pressure advance",
                     "first": True})


class Flow(Benchmark):
    key, name, unit = "flow", "Flow rate", "%"
    summary = "A row of pads, each printed with a different flow adjustment."
    how_to_read = ("Pads run left to right from the start value; the first pad has a tab on its front edge. Pick the "
                   "pad whose top surface is smooth with no gaps between lines and no ridges. New flow ratio = "
                   "current × (1 + pick/100).")
    params = _range_params("%", -30, 30, 1)
    PAD, GAP = 15.0, 3.0

    def defaults(self, printer, nozzle, filament):
        return {"start": -20, "end": 20, "step": 5}

    def plan(self, p, printer, nozzle, filament):
        vals = sweep(p["start"], p["end"], p["step"], 11)
        P, G = self.PAD, self.GAP
        mesh = []
        for i in range(len(vals)):
            mesh += box(i * (P + G), 0, 0, i * (P + G) + P, P, 3)
        mesh += box(P / 2 - 1.5, -3, 0, P / 2 + 1.5, 0.0, 1.2)  # tab on pad 1 (touches only its front face)
        mesh = centered(mesh)
        sections = [{"label": f"{v:+g} %", "value": v, "where": f"pad {i + 1} from the left"}
                    for i, v in enumerate(vals)]
        return Plan(f"Flow pads ({len(vals)} pads)", f"flow-pads-{len(vals)}.stl", mesh,
                    {"skirt_loops": "0", "brim_type": "no_brim", "top_shell_layers": "5",
                     "top_surface_pattern": "monotonic"}, sections,
                    {"kind": "flow", "values": vals, "pad": P, "gap": G})


class Cube(Benchmark):
    key, name = "cube", "20 mm cube"
    summary = "A 20 × 20 × 20 mm cube for dimensional accuracy."
    how_to_read = ("Measure X, Y and Z with calipers away from the corners and note them (e.g. 'X 20.08, Y 19.96, "
                   "Z 20.02'). More than ±0.1 mm points at steps/mm, belts or flow.")

    def plan(self, p, printer, nozzle, filament):
        return Plan("20 mm calibration cube", "cube-20mm.stl", centered(box(0, 0, 0, 20, 20, 20)),
                    {}, [])


class Tolerance(Benchmark):
    key, name, unit = "tolerance", "Fit tolerance", "mm"
    summary = "Square frames with a 10 mm hole and loose pegs with increasing clearance; the peg height tells which is which."
    how_to_read = ("Push each peg into a frame. The shortest peg has the least clearance; each next one is 1 mm "
                   "taller. Pick the smallest clearance that still slides in by hand: use it for parts that fit "
                   "together.")
    params = _range_params("mm", 0, 1, 0.05)
    HOLE = 10.0

    def defaults(self, printer, nozzle, filament):
        return {"start": 0.1, "end": 0.5, "step": 0.1}

    def plan(self, p, printer, nozzle, filament):
        cl = sweep(p["start"], p["end"], p["step"], 8)
        if min(cl) < 0:
            raise BenchmarkError("clearance can't be negative")
        mesh, sections = [], []
        for i, c in enumerate(cl):
            x = i * 20
            mesh += square_ring(x + 8, 8, self.HOLE, 16, 0, 5)
            peg, h = self.HOLE - 2 * c, 6 + i
            mesh += box(x + 8 - peg / 2, 24, 0, x + 8 + peg / 2, 24 + peg, h)
            sections.append({"label": f"{fmt(c)} mm", "value": c, "where": f"peg {i + 1} ({fmt(h)} mm tall)"})
        return Plan(f"Fit tolerance gauge ({len(cl)} pegs)", f"tolerance-{len(cl)}.stl",
                    centered(mesh), {}, sections)


BENCHY_STL = Path(os.environ.get("UCKSLICE_BENCHY_STL", "/app/assets/3DBenchy.stl"))


def read_stl(data: bytes) -> list[Tri]:
    """Triangles of a binary STL (ASCII STL is not needed: the files read here are ours or pinned)."""
    if len(data) < 84:
        raise BenchmarkError("not a binary STL", 500)
    (n,) = struct.unpack_from("<I", data, 80)
    if len(data) < 84 + 50 * n:
        raise BenchmarkError("truncated STL", 500)
    out = []
    for i in range(n):
        v = struct.unpack_from("<9f", data, 84 + 50 * i + 12)
        out.append(((v[0], v[1], v[2]), (v[3], v[4], v[5]), (v[6], v[7], v[8])))
    return out


class Benchy(Benchmark):
    key, name = "benchy", "#3DBenchy"
    summary = ("The #3DBenchy boat (CreativeTools, public domain, CC0): an all-round check of overhangs, bridging, "
               "small details, surface finish and dimensions.")
    how_to_read = ("Look at each feature listed; note what looked off. Reference sizes from 3dbenchy.com: overall "
                   "60.00 x 31.00 x 48.00 mm, cargo box opening 12.00 x 10.81 mm, chimney bore 3.00 mm.")
    _cache: dict[Path, list[Tri]] = {}

    def available(self) -> bool:
        try:
            return BENCHY_STL.is_file() and os.access(BENCHY_STL, os.R_OK)
        except OSError:  # an unreadable assets directory must not stop the app
            return False

    def plan(self, p, printer, nozzle, filament):
        mesh = Benchy._cache.get(BENCHY_STL)
        if mesh is None:
            tris = read_stl(BENCHY_STL.read_bytes())
            z0 = min(q[2] for t in tris for q in t)
            mesh = Benchy._cache[BENCHY_STL] = centered([tuple((q[0], q[1], q[2] - z0) for q in t) for t in tris])
        spots = [("hull", "hull overhang and bow curve (layer shifts, curling)"),
                 ("bridge", "cabin roof and window tops (bridging)"),
                 ("chimney", "chimney (small layers, cooling, stringing)"),
                 ("deck", "deck and top surfaces (top layers, pillowing)"),
                 ("name plate", "stern name plate (fine detail)"),
                 ("cargo box", "cargo box and rod holder (dimensions, holes)")]
        return Plan("#3DBenchy", "3DBenchy.stl", mesh, {},
                    [{"label": k, "value": None, "where": w} for k, w in spots])


BENCHMARKS: dict[str, Benchmark] = {b.key: b for b in (FirstLayer(), TempTower(), Flow(), PressureAdvance(),
                                                       Retraction(), Cube(), Tolerance(), Benchy())}


def available() -> list[Benchmark]:
    """The benchmarks this image can run (Benchy needs its pinned STL)."""
    return [b for b in BENCHMARKS.values() if b.available()]


def get(key: str) -> Benchmark:
    if key not in BENCHMARKS:
        raise BenchmarkError("unknown benchmark", 404)
    return BENCHMARKS[key]


def make_plan(key: str, params: dict | None, printer: dict, nozzle: str, filament: str) -> tuple[Plan, dict]:
    b = get(key)
    if not b.available():
        raise BenchmarkError(f"{b.name} isn't installed in this image", 503)
    p = {**b.defaults(printer, nozzle, filament), **{k: v for k, v in (params or {}).items() if v is not None}}
    for prm in b.params:
        v = p.get(prm.key)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not (prm.min <= v <= prm.max):
            raise BenchmarkError(f"{prm.label} must be a number from {fmt(prm.min)} to {fmt(prm.max)} {prm.unit}")
    p = {k: p[k] for k in (x.key for x in b.params)}
    return b.plan(p, printer, nozzle, filament), p


# --- G-code edits ---------------------------------------------------------------------------------------------------
Z_RE = re.compile(r"^;Z:([-\d.]+)")
E_RE = re.compile(r"\bE(-?[\d.]+)")
X_RE = re.compile(r"\bX(-?[\d.]+)")
Y_RE = re.compile(r"\bY(-?[\d.]+)")


def _section(z: float, height: float, n: int) -> int:
    return min(max(int(math.floor((z - 1e-6) / height)), 0), n - 1)


def _check_relative(lines):
    if not any(ln.startswith("M83") for ln in lines):
        raise BenchmarkError("the G-code does not use relative extrusion (M83); can't apply the benchmark sweep", 500)


def postprocess(path: Path, rec: dict) -> dict:
    """Apply the benchmark sweep to the G-code in place. Returns a short summary of what changed."""
    post = rec.get("post") or {}
    kind = post.get("kind")
    if not kind:
        return {}
    lines = path.read_text().splitlines()
    if not any(Z_RE.match(ln) for ln in lines):
        raise BenchmarkError("found no layers to apply the benchmark to (no ;Z: markers in the G-code)", 500)
    if kind == "z":
        out, done = _post_z(lines, post)
    elif kind == "retract":
        _check_relative(lines)
        out, done = _post_retract(lines, post)
    elif kind == "flow":
        _check_relative(lines)
        out, done = _post_flow(lines, post)
    else:
        raise BenchmarkError(f"unknown benchmark edit {kind!r}", 500)
    path.write_text("\n".join(out) + "\n")
    return {"edits": done}


def _post_z(lines, post):
    values, h = post["values"], post["height"]
    out, done, cur = [], 0, -1
    for ln in lines:
        out.append(ln)
        m = Z_RE.match(ln)
        if not m:
            continue
        s = _section(float(m.group(1)), h, len(values))
        if s != cur:
            if cur >= 0 or post.get("first"):  # section 1 comes from the slicer settings unless told otherwise
                out.append(post["command"].format(v=fmt(values[s])))
                done += 1
            cur = s
    return out, done


def _post_retract(lines, post):
    values, h = post["values"], post["height"]
    out, done, sec, retracted, layers = [], 0, 0, False, False
    for ln in lines:
        m = Z_RE.match(ln)
        if m:
            layers = True
            sec = _section(float(m.group(1)), h, len(values))
        code = ln.split(";", 1)[0].strip()
        if layers and code.startswith(("G1 ", "G0 ")) and not any(a in code for a in ("X", "Y", "Z")):
            e = E_RE.search(code)
            if e:
                L = values[sec]
                if float(e.group(1)) < 0:
                    ln = E_RE.sub(f"E-{L:.5f}", code, count=1) + f" ; uckslice retraction {fmt(L)}"
                    retracted, done = True, done + 1
                elif retracted:
                    ln = E_RE.sub(f"E{L:.5f}", code, count=1) + f" ; uckslice unretract {fmt(L)}"
                    retracted = False
        out.append(ln)
    return out, done


def _post_flow(lines, post):
    """Scale extrusion per pad. The pads run along the model's X axis, turned by the plate's `angle`: a move belongs
    to the pad its midpoint falls in, measured along that direction from the first pad's edge."""
    values, pitch = post["values"], post["pad"] + post["gap"]
    a = math.radians(post.get("angle") or 0)
    ux, uy = math.cos(a), math.sin(a)

    def moves():  # (line, code, start, end, extruding) for G1/G0 moves after the first layer change
        layers, x, y = False, None, None
        for ln in lines:
            if Z_RE.match(ln):
                layers = True
            code = ln.split(";", 1)[0].rstrip()
            if not code.startswith(("G1 ", "G0 ")):
                yield ln, None, None, None, False
                continue
            mx, my, e = X_RE.search(code), Y_RE.search(code), E_RE.search(code)
            nx = float(mx.group(1)) if mx else x
            ny = float(my.group(1)) if my else y
            start = (x, y) if x is not None and y is not None else None
            end = (nx, ny) if nx is not None and ny is not None else None
            ext = layers and bool(e) and float(e.group(1)) > 0 and bool(mx or my) and start is not None
            yield ln, code, start, end, ext
            x, y = nx, ny

    proj = [p[0] * ux + p[1] * uy for _, _, s, t, ext in moves() if ext for p in (s, t)]
    if not proj:
        return lines, 0
    s0 = min(proj)
    out, done = [], 0
    for ln, code, s, t, ext in moves():
        if ext and code.startswith("G1 "):
            mid = ((s[0] + t[0]) / 2) * ux + ((s[1] + t[1]) / 2) * uy
            pad = min(max(int((mid - s0 + post["gap"] / 2) // pitch), 0), len(values) - 1)
            k = 1 + values[pad] / 100
            if k != 1:
                e = E_RE.search(code)
                ln = E_RE.sub(f"E{float(e.group(1)) * k:.5f}", code, count=1)
                done += 1
        out.append(ln)
    return out, done
