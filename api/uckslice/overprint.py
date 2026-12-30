"""Overprinting: a second colour printed onto a finished part, without taking it off the bed (docs/overprint.md).

It answers one question: can the toolhead reach every point of an overlay (water, roads, buildings on a terrain
tile) without hitting the part already on the bed? And it turns one OrcaSlicer slice of base + overlays into one
G-code program that prints each colour in turn, one filament swap per colour. The API (overprint_api.py) runs it on
multi-part 3MF models (read_parts).

The model:

* The toolhead is a stack of solids (:class:`Solid`) placed relative to the nozzle tip: nozzle cone and hex, heater
  block with its sock, part-cooling duct, carriage, gantry beam. Everything above a solid's underside is taken as
  solid too (the toolhead is closed upwards up to the gantry), so only the underside matters.
* The part on the bed is a height map: the highest material in every column (:class:`HeightMap`). Because the
  toolhead is closed upwards, the column maximum is exact for collisions, also for meshes that are not 2.5D.
* The lowest safe tip height at (x, y) is ``max over toolhead offsets (dx, dy) of H(x+dx, y+dy) - underside(dx, dy)``:
  a grey-scale dilation of the height map by the toolhead's underside (:func:`envelope`). Boxes are separable running
  maxima; solids of revolution are split into flat discs, each a union of row runs. Both are O(cells) per run, with the
  van Herk / Gil-Werman running maximum.
* A toolpath is safe where the tip stays above that envelope (:func:`check_moves`, :func:`check_overlay_mesh`).

All lengths are millimetres, in the printer's coordinates (the G-code's X/Y/Z).
"""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

NEG = -np.inf


# ------------------------------------------------------------------------------------------------------- toolhead
@dataclass(frozen=True)
class Solid:
    """One part of the toolhead, relative to the nozzle tip (z up, z = 0 at the tip).

    ``shape="cone"``: a solid of revolution about the nozzle axis, radius ``r0`` at its lowest point ``z``, growing
    linearly to ``r1`` at ``z_top`` (``r0 == r1`` is a cylinder). ``shape="box"``: a box with a flat underside at ``z``
    spanning ``x0..x1`` and ``y0..y1`` around the nozzle axis. ``span_x``: a beam that spans the whole bed along X (the
    gantry); then only ``y0..y1`` matter. ``measured`` is False for values that are estimates and must be checked.
    """
    name: str
    z: float
    shape: str = "box"
    x0: float = 0.0
    x1: float = 0.0
    y0: float = 0.0
    y1: float = 0.0
    r0: float = 0.0
    r1: float = 0.0
    z_top: float = 0.0
    span_x: bool = False
    measured: bool = False
    note: str = ""

    def reach(self) -> float:
        if self.shape == "cone":
            return max(self.r0, self.r1)
        return max(abs(self.x0), abs(self.x1), abs(self.y0), abs(self.y1)) if not self.span_x else max(
            abs(self.y0), abs(self.y1))


@dataclass(frozen=True)
class Toolhead:
    name: str
    solids: tuple[Solid, ...]
    note: str = ""

    def solid(self, name: str) -> Solid:
        for s in self.solids:
            if s.name == name:
                return s
        raise KeyError(name)

    def with_solid(self, name: str, **changes) -> "Toolhead":
        """A copy with one solid changed, e.g. ``ENDER5.with_solid("duct", z=3.2, measured=True)``."""
        self.solid(name)
        return replace(self, solids=tuple(replace(s, **changes) if s.name == name else s for s in self.solids))

    def without(self, name: str) -> "Toolhead":
        """A copy without one solid (e.g. the duct removed for the overlay run)."""
        self.solid(name)
        return replace(self, solids=tuple(s for s in self.solids if s.name != name))

    def gap(self) -> float:
        """Height of the lowest part outside the nozzle itself: terrain that rises more than this next to an overlay is
        hit by the hotend, duct or carriage."""
        return min(s.z for s in self.solids if not s.name.startswith("nozzle"))


# Defaults. Every value with measured=False is an estimate from public product data and photos; docs/overprint.md
# lists what to measure. Axes: +X to the right, +Y to the back of the printer, as the G-code sees them.
ENDER5_MICROSWISS_NG = Toolhead(
    "Ender 5, Micro Swiss NG direct drive (MK8 nozzle, heater block with silicone sock)",
    (
        # MK8 nozzle: 7 mm hex (8.1 mm across corners), short cone to a ~1 mm flat around the 0.4 mm orifice
        Solid("nozzle_cone", 0.0, "cone", r0=0.5, r1=3.5, z_top=2.0, note="MK8 tip: ~1 mm flat, cone up to the hex"),
        Solid("nozzle_hex", 2.0, "cone", r0=4.05, r1=4.05, z_top=4.5, note="7 mm A/F hex, ~4.5 mm below the block"),
        Solid("heater_block", 4.5, "box", -11.0, 11.0, -11.0, 11.0,
              note="20x20x10 MK8-style block + ~1 mm silicone sock; nozzle assumed centred (it is not, quite)"),
        Solid("duct", 4.0, "box", -25.0, 25.0, -25.0, 25.0,
              note="part-cooling duct outlet: lowest point and footprint are guesses"),
        Solid("carriage", 15.0, "box", -35.0, 35.0, -30.0, 40.0, note="extruder, fans, carriage plate"),
        Solid("gantry", 45.0, "box", y0=5.0, y1=30.0, span_x=True,
              note="X beam (2020) behind the nozzle; the Ender 5 bed moves in Z, so this height is fixed"),
    ),
    note="Every dimension is an estimate; measure the printer (docs/overprint.md, 'Measurements').",
)

SNAPMAKER_A350_SINGLE = Toolhead(
    "Snapmaker 2.0 A350, single-extrusion 3D printing module",
    (
        Solid("nozzle_cone", 0.0, "cone", r0=0.5, r1=3.0, z_top=1.5),
        Solid("nozzle_hex", 1.5, "cone", r0=4.05, r1=4.05, z_top=4.0),
        Solid("heater_block", 4.0, "box", -9.0, 9.0, -9.0, 9.0, note="inside the module's front shroud"),
        Solid("duct", 6.0, "box", -45.0, 45.0, -25.5, 25.5,
              note="module underside; footprint = the published 90 x 51 mm module size, nozzle assumed centred"),
        Solid("gantry", 30.0, "box", y0=25.5, y1=110.0, span_x=True,
              note="X linear module behind the head; the A350 gantry moves in Z, the bed in Y"),
    ),
    note="Module size 90 x 51 x 91.5 mm is published by Snapmaker; everything else is an estimate.",
)

TOOLHEADS = {"ender5": ENDER5_MICROSWISS_NG, "a350": SNAPMAKER_A350_SINGLE}


# ------------------------------------------------------------------------------------------------------- height map
@dataclass
class HeightMap:
    """Heights on a regular grid. ``z[j, i]`` is the cell centred at ``(x0 + i*res, y0 + j*res)``. For the base
    (``kind="top"``) empty cells are the bed, 0; for an overlay's underside (``kind="bottom"``) they are NaN."""
    z: np.ndarray
    x0: float
    y0: float
    res: float

    @property
    def shape(self) -> tuple[int, int]:
        return self.z.shape

    def xs(self) -> np.ndarray:
        return self.x0 + self.res * np.arange(self.z.shape[1])

    def ys(self) -> np.ndarray:
        return self.y0 + self.res * np.arange(self.z.shape[0])

    def index(self, x, y):
        return (np.rint((np.asarray(y) - self.y0) / self.res).astype(int),
                np.rint((np.asarray(x) - self.x0) / self.res).astype(int))

    def like(self, z: np.ndarray) -> "HeightMap":
        return HeightMap(z, self.x0, self.y0, self.res)

    @classmethod
    def grid(cls, x_min: float, y_min: float, x_max: float, y_max: float, res: float, fill=0.0) -> "HeightMap":
        nx = int(math.ceil((x_max - x_min) / res)) + 1
        ny = int(math.ceil((y_max - y_min) / res)) + 1
        return cls(np.full((ny, nx), fill, float), x_min, y_min, res)

    @classmethod
    def from_function(cls, f, x_min, y_min, x_max, y_max, res) -> "HeightMap":
        hm = cls.grid(x_min, y_min, x_max, y_max, res)
        X, Y = np.meshgrid(hm.xs(), hm.ys())
        hm.z = np.asarray(f(X, Y), float)
        return hm

    @classmethod
    def from_triangles(cls, tris: np.ndarray, res: float, kind: str = "top", frame: "HeightMap | None" = None,
                       margin: float = 0.0) -> "HeightMap":
        """Rasterise a mesh (n x 3 x 3) on ``frame``'s grid (or a grid around the mesh, ``margin`` wider).

        ``kind="top"``: the highest material per column (upward faces at cell centres, plus points along the edges of
        near-vertical walls, so a thin wall is not missed). ``kind="bottom"``: the lowest underside per column (downward faces);
        NaN where there is none.
        """
        tris = np.asarray(tris, float).reshape(-1, 3, 3)
        if frame is None:
            lo, hi = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
            hm = cls.grid(lo[0] - margin, lo[1] - margin, hi[0] + margin, hi[1] + margin, res, NEG)
        else:
            hm = cls(np.full(frame.shape, NEG), frame.x0, frame.y0, frame.res)
            res = hm.res
        top = kind == "top"
        sign = 1.0 if top else -1.0
        acc = np.full(hm.shape, NEG)  # max of sign*z
        a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
        nz = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
        faces = tris[(nz > 1e-12) if top else (nz < -1e-12)]
        _raster_faces(acc, hm, faces, sign)
        if top:  # tops of (near-)vertical walls, which cover no cell centre: points along their edges
            n = np.cross(b - a, c - a)
            steep = np.abs(n[:, 2]) <= 0.1 * np.linalg.norm(n, axis=1)
            if steep.any():
                _splat(acc, hm, _edge_points(tris[steep], res / 2), 1.0)
        out = sign * acc
        out[~np.isfinite(acc)] = 0.0 if top else np.nan
        hm.z = out
        return hm

    def union(self, other: "HeightMap") -> "HeightMap":
        """The higher of two top maps on the same grid (base plus an overlay printed earlier)."""
        assert self.shape == other.shape and self.res == other.res
        return self.like(np.maximum(self.z, np.nan_to_num(other.z, nan=0.0)))

    def padded(self, cells: int, fill=0.0) -> "HeightMap":
        z = np.pad(self.z, cells, constant_values=fill)
        return HeightMap(z, self.x0 - cells * self.res, self.y0 - cells * self.res, self.res)


def _raster_faces(acc, hm: HeightMap, faces: np.ndarray, sign: float, small: int = 6) -> None:
    """max(sign*z) of each face at every cell centre inside it. Small faces in one vectorised pass, big ones alone."""
    if not len(faces):
        return
    fx = (faces[..., 0] - hm.x0) / hm.res
    fy = (faces[..., 1] - hm.y0) / hm.res
    i0, i1 = np.ceil(fx.min(1)).astype(int), np.floor(fx.max(1)).astype(int)
    j0, j1 = np.ceil(fy.min(1)).astype(int), np.floor(fy.max(1)).astype(int)
    big = ((i1 - i0) >= small) | ((j1 - j0) >= small)
    ny, nx = hm.shape

    def fill(sel, oi, oj):
        I = i0[sel, None] + oi[None, :]
        J = j0[sel, None] + oj[None, :]
        px, py = I.astype(float), J.astype(float)
        x, y, z = fx[sel], fy[sel], faces[sel, :, 2]
        d = (y[:, 1] - y[:, 2]) * (x[:, 0] - x[:, 2]) + (x[:, 2] - x[:, 1]) * (y[:, 0] - y[:, 2])
        d = np.where(np.abs(d) < 1e-15, np.nan, d)[:, None]
        l0 = ((y[:, 1, None] - y[:, 2, None]) * (px - x[:, 2, None]) + (x[:, 2, None] - x[:, 1, None]) * (
            py - y[:, 2, None])) / d
        l1 = ((y[:, 2, None] - y[:, 0, None]) * (px - x[:, 2, None]) + (x[:, 0, None] - x[:, 2, None]) * (
            py - y[:, 2, None])) / d
        l2 = 1 - l0 - l1
        eps = -1e-9
        ok = (l0 >= eps) & (l1 >= eps) & (l2 >= eps) & (I >= 0) & (I < nx) & (J >= 0) & (J < ny)
        ok &= (I <= i1[sel, None]) & (J <= j1[sel, None])
        zz = sign * (l0 * z[:, 0, None] + l1 * z[:, 1, None] + l2 * z[:, 2, None])
        np.maximum.at(acc, (J[ok], I[ok]), zz[ok])

    sel = np.nonzero(~big)[0]
    if len(sel):
        oj, oi = np.meshgrid(np.arange(small), np.arange(small), indexing="ij")
        for k in range(0, len(sel), 200_000):
            fill(sel[k:k + 200_000], oi.ravel(), oj.ravel())
    for t in np.nonzero(big)[0]:
        w, h = i1[t] - i0[t] + 1, j1[t] - j0[t] + 1
        oj, oi = np.meshgrid(np.arange(h), np.arange(w), indexing="ij")
        fill(np.array([t]), oi.ravel(), oj.ravel())


def _edge_points(tris: np.ndarray, step: float) -> np.ndarray:
    edges = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    length = np.linalg.norm(edges[:, 1, :2] - edges[:, 0, :2], axis=1)
    n = np.maximum(1, np.ceil(length / step).astype(int))
    out = [edges[:, 0]]
    for k in np.unique(n):
        e = edges[n == k]
        t = np.arange(1, k + 1) / k
        out.append((e[:, None, 0] + t[None, :, None] * (e[:, None, 1] - e[:, None, 0])).reshape(-1, 3))
    return np.concatenate(out)


def _splat(acc, hm: HeightMap, pts: np.ndarray, sign: float) -> None:
    j, i = hm.index(pts[:, 0], pts[:, 1])
    ok = (i >= 0) & (i < hm.shape[1]) & (j >= 0) & (j < hm.shape[0])
    np.maximum.at(acc, (j[ok], i[ok]), sign * pts[ok, 2])


# ------------------------------------------------------------------------------------------------------- dilation
def _window_max(a: np.ndarray, lo: int, hi: int, axis: int) -> np.ndarray:
    """out[i] = max(a[i+lo .. i+hi]) along ``axis``; outside the array counts as -inf. O(n) (van Herk/Gil-Werman)."""
    k = hi - lo + 1
    a = np.moveaxis(a, axis, -1)
    n = a.shape[-1]
    L, R = max(0, -lo), max(0, hi)
    total = -(-(n + L + R) // k) * k + k
    p = np.full(a.shape[:-1] + (total,), NEG)
    p[..., L:L + n] = a
    blocks = p.reshape(a.shape[:-1] + (total // k, k))
    g = np.maximum.accumulate(blocks, axis=-1).reshape(p.shape)
    h = np.maximum.accumulate(blocks[..., ::-1], axis=-1)[..., ::-1].reshape(p.shape)
    s = lo + L
    return np.moveaxis(np.maximum(h[..., s:s + n], g[..., s + k - 1:s + k - 1 + n]), -1, axis)


def _dilate_rows(z: np.ndarray, rows: dict[int, tuple[int, int]]) -> np.ndarray:
    """max over the offsets {(dy, dx): lo <= dx <= hi for (lo, hi) = rows[dy]} of z[j+dy, i+dx]."""
    cache: dict[tuple[int, int], np.ndarray] = {}
    out = np.full_like(z, NEG)
    n = z.shape[0]
    for dy, (lo, hi) in rows.items():
        if (lo, hi) not in cache:
            cache[(lo, hi)] = _window_max(z, lo, hi, axis=1)
        src = cache[(lo, hi)]
        if abs(dy) >= n:
            continue
        if dy >= 0:  # out[j] = max(out[j], src[j + dy])
            np.maximum(out[:n - dy], src[dy:], out=out[:n - dy])
        else:
            np.maximum(out[-dy:], src[:n + dy], out=out[-dy:])
    return out


def _cells(v: float, res: float, up: bool) -> int:
    """Grid offset that covers a toolhead edge at ``v`` mm: cells whose square reaches it count (conservative)."""
    return int(math.floor(v / res + 0.5)) if up else int(math.ceil(v / res - 0.5))


def _solid_need(z: np.ndarray, s: Solid, res: float) -> np.ndarray:
    """Lowest safe tip height because of one solid: max over its footprint of H - underside."""
    if s.span_x:
        rowmax = z.max(axis=1, keepdims=True)
        m = _window_max(rowmax, _cells(s.y0, res, False), _cells(s.y1, res, True), axis=0)
        return np.broadcast_to(m - s.z, z.shape).copy()
    if s.shape == "box":
        m = _window_max(z, _cells(s.x0, res, False), _cells(s.x1, res, True), axis=1)
        m = _window_max(m, _cells(s.y0, res, False), _cells(s.y1, res, True), axis=0)
        return m - s.z
    # Solid of revolution: discs of growing radius r_k, each at the height of the cone at r_(k-1), so the band between
    # two radii is taken at its lowest point (conservative). Using whole discs, not rings, gives the same maximum: an
    # inner offset also counted with a higher underside only contributes less.
    out = np.full_like(z, NEG)
    steps = max(1, int(math.ceil((s.r1 - s.r0) / res))) if s.r1 > s.r0 else 0
    for k in range(steps + 1):
        r = s.r0 + (s.r1 - s.r0) * k / steps if steps else s.r0
        zb = s.z + (s.z_top - s.z) * max(0, k - 1) / steps if steps else s.z
        n = int(math.floor(r / res + 0.5))
        rows = {}
        for dy in range(-n, n + 1):
            ddy = max(0.0, abs(dy) * res - res / 2)  # nearest point of that row of cells to the axis
            if ddy > r:
                continue
            hx = int(math.floor(math.sqrt(r * r - ddy * ddy) / res + 0.5))
            rows[dy] = (-hx, hx)
        np.maximum(out, _dilate_rows(z, rows) - zb, out=out)
    return out


@dataclass
class Envelope:
    """Lowest safe nozzle-tip height over a padded copy of the base map, overall and per toolhead solid."""
    hm: HeightMap  # the padded base
    need: np.ndarray
    by: dict[str, np.ndarray]
    toolhead: Toolhead

    def at(self, x, y) -> np.ndarray:
        """Conservative: the highest of the up-to-four cells around each point."""
        return self._sample(self.need, x, y)

    def _sample(self, arr, x, y) -> np.ndarray:
        x, y = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(y, float))
        fx, fy = (x - self.hm.x0) / self.hm.res, (y - self.hm.y0) / self.hm.res
        i0, j0 = np.floor(fx).astype(int), np.floor(fy).astype(int)
        ny, nx = arr.shape
        out = np.full(x.shape, NEG)
        for dj in (0, 1):
            for di in (0, 1):
                i = np.clip(i0 + di, 0, nx - 1)
                j = np.clip(j0 + dj, 0, ny - 1)
                v = np.where((i0 + di >= 0) & (i0 + di < nx) & (j0 + dj >= 0) & (j0 + dj < ny), arr[j, i], 0.0)
                out = np.maximum(out, v)
        return out

    def culprit(self, x, y) -> list[str]:
        names = list(self.by)
        stack = np.stack([self._sample(self.by[n], x, y) for n in names])
        return [names[k] for k in np.argmax(stack, axis=0)]

    def safe_z(self, margin: float = 1.0) -> float:
        """A travel height that clears the whole part (the carriage included, not the gantry)."""
        return float(np.max(self.hm.z)) + margin


def envelope(base: HeightMap, toolhead: Toolhead) -> Envelope:
    pad = int(math.ceil(max(s.reach() for s in toolhead.solids if not s.span_x) / base.res)) + 2
    hm = base.padded(pad, 0.0)
    z = np.nan_to_num(hm.z, nan=0.0)
    by = {s.name: _solid_need(z, s, hm.res) for s in toolhead.solids}
    need = np.maximum.reduce(list(by.values()))
    return Envelope(hm, need, by, toolhead)


# ------------------------------------------------------------------------------------------------------- G-code
@dataclass
class Move:
    x0: float
    y0: float
    z0: float
    x1: float
    y1: float
    z1: float
    e: float
    line: int
    feature: str = ""
    tool: int = 0

    @property
    def extruding(self) -> bool:
        return self.e > 1e-6 and (abs(self.x1 - self.x0) + abs(self.y1 - self.y0)) > 1e-9


_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


def _words(code: str) -> dict[str, float]:
    return {k.upper(): float(v) for k, v in _WORD.findall(code)}


def parse_gcode(text: str) -> list[Move]:
    """Linear moves of a G-code program (G0/G1, G2/G3 split into chords), in absolute coordinates.

    Follows G90/G91, M82/M83, G92 and tool changes (T<n>), and Orca's ``;TYPE:`` comments. Moves before the first
    absolute X/Y/Z after a homing are skipped (the position is not known).
    """
    moves: list[Move] = []
    pos = [None, None, None]
    e_abs, xyz_abs, e_last = True, True, 0.0
    feature, tool = "", 0
    for n, raw in enumerate(text.splitlines(), 1):
        code, _, comment = raw.partition(";")
        if comment.startswith("TYPE:"):
            feature = comment[5:].strip()
        code = code.strip()
        if not code:
            continue
        head = code.split()[0].upper()
        if head == "G90":
            xyz_abs = True
        elif head == "G91":
            xyz_abs = False
        elif head == "M82":
            e_abs = True
        elif head == "M83":
            e_abs = False
        elif head == "G28":
            for a in [a for a in "XYZ" if a in code[3:].upper()] or list("XYZ"):
                pos["XYZ".index(a)] = None
        elif head == "G92":
            w = _words(code[3:])
            if "E" in w:
                e_last = w["E"]
            for k, a in enumerate("XYZ"):
                if a in w:
                    pos[k] = w[a]
        elif re.fullmatch(r"T\d+", head):
            tool = int(head[1:])
        elif head in ("G0", "G1", "G00", "G01", "G2", "G3", "G02", "G03"):
            w = _words(code[len(head):])
            new = list(pos)
            for k, a in enumerate("XYZ"):
                if a in w:
                    if xyz_abs or pos[k] is None:
                        new[k] = w[a]
                    else:
                        new[k] = pos[k] + w[a]
            de = 0.0
            if "E" in w:
                de = w["E"] - e_last if e_abs else w["E"]
                if e_abs:
                    e_last = w["E"]
            if None in pos or None in new:
                pos = new
                continue
            pts = [tuple(new)]
            if head in ("G2", "G3", "G02", "G03") and ("I" in w or "J" in w):
                pts = _arc(pos, new, w.get("I", 0.0), w.get("J", 0.0), head in ("G2", "G02"))
            prev = pos
            seg_e = de / len(pts)
            for p in pts:
                moves.append(Move(prev[0], prev[1], prev[2], p[0], p[1], p[2], seg_e, n, feature, tool))
                prev = p
            pos = new
    return moves


def _arc(p0, p1, i, j, cw, seg=0.5):
    cx, cy = p0[0] + i, p0[1] + j
    r = math.hypot(i, j)
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    a1 = math.atan2(p1[1] - cy, p1[0] - cx)
    if cw:
        while a1 >= a0:
            a1 -= 2 * math.pi
    else:
        while a1 <= a0:
            a1 += 2 * math.pi
    n = max(1, int(abs(a1 - a0) * r / seg))
    return [(cx + r * math.cos(a0 + (a1 - a0) * k / n), cy + r * math.sin(a0 + (a1 - a0) * k / n),
             p0[2] + (p1[2] - p0[2]) * k / n) for k in range(1, n + 1)]


# ------------------------------------------------------------------------------------------------------- checks
@dataclass
class Region:
    """A connected patch of collisions."""
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    z_min: float
    z_max: float
    worst: float  # most negative clearance, mm
    culprit: str  # the toolhead solid that hits there
    samples: int
    lines: tuple[int, int] = (0, 0)  # first and last G-code line, when checked from G-code

    def describe(self) -> str:
        where = f"X {self.x_min:.1f}..{self.x_max:.1f}, Y {self.y_min:.1f}..{self.y_max:.1f}"
        at = f"Z {self.z_min:.2f}..{self.z_max:.2f}"
        ln = f", lines {self.lines[0]}..{self.lines[1]}" if self.lines[1] else ""
        return f"{self.culprit} hits the part by {-self.worst:.2f} mm at {where}, {at}{ln}"


@dataclass
class Report:
    ok: bool
    min_clearance: float
    worst_at: tuple[float, float, float] | None
    regions: list[Region] = field(default_factory=list)
    travel_regions: list[Region] = field(default_factory=list)
    samples: int = 0

    def summary(self) -> str:
        if self.samples == 0:
            return "nothing to check"
        head = (f"OK: the toolhead clears the part everywhere, by at least {self.min_clearance:.2f} mm"
                if self.ok else
                f"COLLIDES in {len(self.regions)} region(s), worst {-self.min_clearance:.2f} mm: print the overlay "
                "separately and glue it in place, or change the toolhead/geometry")
        lines = [head] + ["  " + r.describe() for r in self.regions[:20]]
        if self.travel_regions:
            lines.append(f"  {len(self.travel_regions)} travel move region(s) pass through the part; "
                         "make_overlay_program() lifts those travels")
        return "\n".join(lines)


def _regions(env: Envelope, x, y, z, clr, lines, cell: float = 2.0) -> list[Region]:
    if not len(x):
        return []
    keys = list(zip(np.floor(x / cell).astype(int).tolist(), np.floor(y / cell).astype(int).tolist()))
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for k in keys:
        parent.setdefault(k, k)
    for k in list(parent):
        for d in ((1, 0), (0, 1), (1, 1), (1, -1)):
            m = (k[0] + d[0], k[1] + d[1])
            if m in parent:
                parent[find(m)] = find(k)
    groups: dict[tuple[int, int], list[int]] = {}
    for idx, k in enumerate(keys):
        groups.setdefault(find(k), []).append(idx)
    culprits = env.culprit(x, y)
    out = []
    for idx in groups.values():
        ii = np.array(idx)
        w = ii[np.argmin(clr[ii])]
        ln = lines[ii] if lines is not None else None
        out.append(Region(float(x[ii].min()), float(y[ii].min()), float(x[ii].max()), float(y[ii].max()),
                          float(z[ii].min()), float(z[ii].max()), float(clr[w]), culprits[w], len(ii),
                          (int(ln.min()), int(ln.max())) if ln is not None else (0, 0)))
    return sorted(out, key=lambda r: r.worst)


def check_points(env: Envelope, x, y, z, margin: float = 0.0, lines=None) -> Report:
    x, y, z = (np.asarray(v, float) for v in (x, y, z))
    if not len(x):
        return Report(True, math.inf, None)
    clr = z - env.at(x, y)
    bad = clr < margin
    k = int(np.argmin(clr))
    regions = _regions(env, x[bad], y[bad], z[bad], clr[bad], None if lines is None else np.asarray(lines)[bad])
    return Report(not bad.any(), float(clr[k]), (float(x[k]), float(y[k]), float(z[k])), regions, samples=len(x))


def _sample_moves(moves: list[Move], step: float):
    """Points along every move, at most ``step`` apart, ends included; and the G-code line of each point."""
    if not moves:
        return (np.zeros(0),) * 4
    a = np.array([(m.x0, m.y0, m.z0, m.x1, m.y1, m.z1, m.line) for m in moves], float)
    n = np.maximum(1, np.ceil(np.hypot(a[:, 3] - a[:, 0], a[:, 4] - a[:, 1]) / step)).astype(int)
    idx = np.repeat(np.arange(len(a)), n + 1)
    start = np.repeat(np.cumsum(n + 1) - (n + 1), n + 1)
    t = (np.arange(len(idx)) - start) / n[idx]
    p = a[idx]
    return (p[:, 0] + t * (p[:, 3] - p[:, 0]), p[:, 1] + t * (p[:, 4] - p[:, 1]),
            p[:, 2] + t * (p[:, 5] - p[:, 2]), p[:, 6].astype(int))


def check_moves(env: Envelope, moves: list[Move], margin: float = 0.0, tool: int | None = None) -> Report:
    """Check an overlay's toolpath against the base: every extrusion sampled at half a cell; travels reported apart
    (they can be lifted, an extrusion cannot)."""
    sel = [m for m in moves if tool is None or m.tool == tool]
    ext = [m for m in sel if m.extruding]
    # travels without any E; wipes (E < 0) retrace an extrusion, which is checked already
    trv = [m for m in sel if abs(m.e) < 1e-9 and (abs(m.x1 - m.x0) + abs(m.y1 - m.y0)) > 1e-9]
    step = env.hm.res / 2
    x, y, z, ln = _sample_moves(ext, step)
    rep = check_points(env, x, y, z, margin, ln)
    tx, ty, tz, tl = _sample_moves(trv, step)
    if len(tx):
        tc = tz - env.at(tx, ty)
        bad = tc < margin
        rep.travel_regions = _regions(env, tx[bad], ty[bad], tz[bad], tc[bad], tl[bad])
    return rep


def check_gcode(env: Envelope, gcode: str, margin: float = 0.0, tool: int | None = None) -> Report:
    return check_moves(env, parse_gcode(gcode), margin, tool)


def _erode(mask: np.ndarray, cells: int) -> np.ndarray:
    if cells <= 0:
        return mask
    m = np.where(mask, 0.0, 1.0)
    rows = {dy: (-cells, cells) for dy in range(-cells, cells + 1)}
    return _dilate_rows(m, rows) <= 0


def overlay_points(overlay_bottom: HeightMap, first_layer: float = 0.2, line_width: float = 0.45):
    """The binding nozzle-tip positions of an overlay: x, y, z arrays. A planar-layer print reaches every column of
    the overlay first at its lowest layer, so the binding tip height is the overlay's underside plus one layer. The
    outer wall's centre line runs half a line width inside the outline, so the outline is eroded by that much (a
    sliver thinner than one line keeps its cells)."""
    ob = overlay_bottom
    inside = np.isfinite(ob.z)
    mask = _erode(inside, int(math.floor(line_width / 2 / ob.res)))
    if not mask.any():
        mask = inside
    jj, ii = np.nonzero(mask)
    return ob.x0 + ii * ob.res, ob.y0 + jj * ob.res, ob.z[jj, ii] + first_layer


def check_overlay_mesh(env: Envelope, overlay_bottom: HeightMap, first_layer: float = 0.2,
                       line_width: float = 0.45, margin: float = 0.0) -> Report:
    """Check an overlay from its mesh before slicing (see overlay_points)."""
    x, y, z = overlay_points(overlay_bottom, first_layer, line_width)
    return check_points(env, x, y, z, margin)


# ------------------------------------------------------------------------------------------------------- meshes
def heightfield_solid(hm: HeightMap, mask: np.ndarray | None = None, bottom: np.ndarray | float = 0.0) -> np.ndarray:
    """Triangles (n x 3 x 3) of a closed, manifold solid between ``bottom`` and the height map. Grid points are
    vertices; a grid square is part of the solid when all four of its corners are in ``mask``. Walls stand on the
    outline of those squares. For test terrains and overlays."""
    ny, nx = hm.shape
    mask = np.ones((ny, nx), bool) if mask is None else np.asarray(mask, bool)
    bot = np.broadcast_to(np.asarray(bottom, float), (ny, nx))
    X, Y = np.meshgrid(hm.xs(), hm.ys())
    top_v = np.stack([X, Y, hm.z], -1)
    bot_v = np.stack([X, Y, bot], -1)
    quad = mask[:-1, :-1] & mask[1:, :-1] & mask[:-1, 1:] & mask[1:, 1:]
    jj, ii = np.nonzero(quad)
    a, b, c, d = (jj, ii), (jj, ii + 1), (jj + 1, ii + 1), (jj + 1, ii)  # counter-clockwise from above
    T, B = top_v, bot_v
    tris = [np.stack([T[a], T[b], T[c]], 1), np.stack([T[a], T[c], T[d]], 1),
            np.stack([B[a], B[c], B[b]], 1), np.stack([B[a], B[d], B[c]], 1)]
    padded = np.pad(quad, 1)
    # outline edges: (neighbour offset, edge start corner, edge end corner), keeping the outward normal
    for (dj, di), p, q in (((-1, 0), a, b), ((0, 1), b, c), ((1, 0), c, d), ((0, -1), d, a)):
        out = ~padded[jj + 1 + dj, ii + 1 + di]
        p2, q2 = (p[0][out], p[1][out]), (q[0][out], q[1][out])
        tris += [np.stack([B[p2], B[q2], T[q2]], 1), np.stack([B[p2], T[q2], T[p2]], 1)]
    return np.concatenate(tris).astype(np.float32)
def write_stl(tris: np.ndarray, path: Path) -> None:
    tris = np.asarray(tris, np.float32).reshape(-1, 3, 3)
    rec = np.zeros(len(tris), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["v"] = tris
    Path(path).write_bytes(b"uckslice overprint".ljust(80, b" ") + struct.pack("<I", len(tris)) + rec.tobytes())


def write_3mf(path: Path, parts: list[tuple[str, np.ndarray, int]], name: str = "overprint") -> None:
    """One object made of several parts, each with its own filament (1-based), at their true positions: the base
    and its overlays. OrcaSlicer slices them as one object on one layer grid, so each overlay's layers line up with
    the terraces of the base under it. Written in the Bambu/Orca 3MF layout (components + model_settings.config)."""
    import zipfile
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")  # noqa: E731
    objs, comps, cfg = [], [], []
    for k, (pname, tris, filament) in enumerate(parts, 1):
        v = np.asarray(tris, float).reshape(-1, 3)
        t = _vertex_ids(v.reshape(-1, 3, 3), 1e-5)
        uniq = np.zeros((int(t.max()) + 1 if len(t) else 0, 3))
        uniq[t.ravel()] = v
        t = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]
        verts = "".join(f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in uniq)
        trs = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
        objs.append(f'<object id="{k}" name="{esc(pname)}" type="model"><mesh><vertices>{verts}</vertices>'
                    f'<triangles>{trs}</triangles></mesh></object>')
        comps.append(f'<component objectid="{k}"/>')
        cfg.append(f'<part id="{k}" subtype="normal_part"><metadata key="name" value="{esc(pname)}"/>'
                   f'<metadata key="extruder" value="{filament}"/></part>')
    top = len(parts) + 1
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             '<metadata name="Application">uckslice overprint</metadata><resources>' + "".join(objs)
             + f'<object id="{top}" name="{esc(name)}" type="model"><components>{"".join(comps)}</components></object>'
             f'</resources><build><item objectid="{top}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/></build></model>')
    settings = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>'
                f'<object id="{top}"><metadata key="name" value="{esc(name)}"/>'
                f'<metadata key="extruder" value="{parts[0][2]}"/>' + "".join(cfg) + '</object></config>')
    types = ('<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
             'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
             'relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.'
             '3dmanufacturing-3dmodel+xml"/><Default Extension="config" ContentType="text/xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/'
            'package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", settings)


_NS_PROD = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"


def _transform(text: str | None) -> np.ndarray:
    """A 3MF transform "m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32" as a 4 x 3 matrix (row vectors: p' = [p 1] M)."""
    if not text:
        return np.vstack([np.eye(3), np.zeros(3)])
    v = [float(t) for t in text.split()]
    if len(v) != 12:
        raise ValueError(f"bad 3MF transform {text!r}")
    return np.array(v).reshape(4, 3)


@dataclass
class Part:
    """A named part of a multi-part 3MF: its triangles in bed coordinates, the extruder the file gives it (1-based;
    terrainprint's overprint export numbers them in print order: land 1, water 2, roads 3, buildings 4) and its
    display colour (#rrggbb, from 3MF basematerials), when the file says."""
    name: str
    tris: np.ndarray
    extruder: int | None = None
    colour: str | None = None


def read_parts(data: bytes) -> list[Part]:
    """The named parts of a 3MF, in bed coordinates (component and build transforms applied), ordered by extruder
    (parts without one last, in file order).

    One object made of components (the overprint layout: land, water, roads, buildings at their true positions) gives
    one part per component, named by the Bambu/Orca Metadata/model_settings.config part name, else the component
    object's name attribute. Components may live in other model files (3MF production extension, p:path). An object
    with its own mesh is one part. Parts with the same name are joined; modifier, support-blocker and other non-normal
    parts are left out."""
    import io
    import xml.etree.ElementTree as ET
    import zipfile
    from uckslice.thumbnails import _local

    # Streamed (iterparse, elements cleared as they are read): an export of 600 000 triangles is a 40 MB XML file,
    # which as an element tree took 670 MB and 18 s.
    objects: dict[tuple[str, str], dict] = {}  # (model path, id) -> {attrs, mesh, components}
    materials: dict[tuple[str, str], list[str | None]] = {}  # basematerials group -> display colours
    builds: dict[str, list[dict]] = {}  # model path -> its build items' attributes
    cfg_parts: dict[str, dict[str, tuple[str | None, str, int | None]]] = {}  # object -> part -> (name, subtype, ext)

    def parse_model(path: str, stream) -> None:
        obj = None
        verts: list[tuple[float, float, float]] = []
        tris: list[tuple[int, int, int]] = []
        group: list[str | None] | None = None
        for ev, e in ET.iterparse(stream, events=("start", "end")):
            tag = _local(e.tag)
            if ev == "start":
                if tag == "object":
                    obj = {"attrs": dict(e.attrib), "mesh": None, "components": []}
                    verts, tris = [], []
                elif tag == "basematerials":
                    group = []
                    materials[(path, e.get("id"))] = group
                elif tag == "build":
                    builds[path] = []
                continue
            if tag == "vertex":
                verts.append((float(e.get("x")), float(e.get("y")), float(e.get("z"))))
            elif tag == "triangle":
                tris.append((int(e.get("v1")), int(e.get("v2")), int(e.get("v3"))))
            elif tag == "mesh" and obj is not None:
                v, t = np.array(verts, float).reshape(-1, 3), np.array(tris, np.int64).reshape(-1, 3)
                if len(t) and (t.min() < 0 or t.max() >= len(v)):
                    raise ValueError("3MF triangle names a missing vertex")
                obj["mesh"] = v[t] if len(t) else np.zeros((0, 3, 3))
                verts, tris = [], []
            elif tag == "component" and obj is not None:
                obj["components"].append((e.get("objectid"), e.get(_NS_PROD + "path") or path, e.get("transform")))
            elif tag == "object" and obj is not None:
                objects[(path, obj["attrs"].get("id"))] = obj
                obj = None
            elif tag == "base" and group is not None:
                group.append(e.get("displaycolor"))
            elif tag == "item" and path in builds:
                builds[path].append(dict(e.attrib))
            if tag in ("vertex", "triangle", "mesh", "object", "component", "item", "base"):
                e.clear()

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        for n in names:
            if n.lower().endswith(".model"):
                with z.open(n) as f:
                    parse_model("/" + n.lstrip("/"), f)
        if "Metadata/model_settings.config" in names:
            for o in ET.fromstring(z.read("Metadata/model_settings.config")).iter("object"):
                parts = {}
                for p in o.iter("part"):
                    meta = {m.get("key"): m.get("value") for m in p.iter("metadata")}
                    ext = meta.get("extruder")
                    parts[p.get("id")] = (meta.get("name"), p.get("subtype") or "normal_part",
                                          int(ext) if ext and ext.strip().isdigit() else None)
                cfg_parts[o.get("id")] = parts
    if not objects:
        raise ValueError("no 3D model in the 3MF")
    if not builds:
        raise ValueError("the 3MF has no build items")

    def colour_of(path: str, obj) -> str | None:
        a = (obj or {}).get("attrs", {})
        if a.get("pid") is None:
            return None
        group = materials.get((path, a["pid"])) or []
        k = int(a.get("pindex") or 0)
        c = group[k] if 0 <= k < len(group) else None
        return c[:7].lower() if c and c.startswith("#") and len(c) >= 7 else None

    def apply(tris: np.ndarray, m: np.ndarray) -> np.ndarray:
        return tris @ m[:3] + m[3]

    def flatten(path: str, oid: str, m: np.ndarray, depth: int = 0) -> np.ndarray:
        """All triangles of an object, its components included."""
        if depth > 16:
            raise ValueError("3MF components nest too deeply")
        obj = objects.get((path, oid))
        if obj is None:
            raise ValueError(f"3MF object {oid} is missing")
        own = obj["mesh"]
        out = [apply(own, m)] if own is not None and len(own) else []
        for cid, cpath, ctr in obj["components"]:
            cm = _transform(ctr)
            sub = flatten(cpath, cid, np.vstack([cm[:3] @ m[:3], cm[3] @ m[:3] + m[3]]), depth + 1)
            if len(sub):
                out.append(sub)
        return np.concatenate(out) if out else np.zeros((0, 3, 3))

    found: dict[str, list[np.ndarray]] = {}
    info: dict[str, tuple[int | None, str | None]] = {}
    for root_path, items in builds.items():
        for item in items:
            path = item.get(_NS_PROD + "path") or root_path
            oid = item.get("objectid")
            top = objects.get((path, oid))
            if top is None:
                raise ValueError(f"3MF build item names a missing object {oid}")
            bm = _transform(item.get("transform"))
            cfg = cfg_parts.get(oid, {})
            if not top["components"]:
                own = cfg.get(oid, (None, "normal_part", None))
                nm = own[0] or top["attrs"].get("name") or f"object {oid}"
                found.setdefault(nm, []).append(flatten(path, oid, bm))
                info.setdefault(nm, (own[2], colour_of(path, top)))
                continue
            for k, (cid, cpath, ctr) in enumerate(top["components"], 1):
                cname, subtype, ext = cfg.get(cid, (None, "normal_part", None))
                if subtype != "normal_part":
                    continue
                child = objects.get((cpath, cid))
                nm = cname or (child["attrs"].get("name") if child is not None else None) or f"part {k}"
                cm = _transform(ctr)
                m = np.vstack([cm[:3] @ bm[:3], cm[3] @ bm[:3] + bm[3]])
                found.setdefault(nm, []).append(flatten(cpath, cid, m))
                info.setdefault(nm, (ext, colour_of(cpath, child)))
    out = [Part(n, np.concatenate(t), *info.get(n, (None, None))) for n, t in found.items() if sum(len(a) for a in t)]
    return sorted(out, key=lambda p: p.extruder if p.extruder is not None else 1 << 30)


def _vertex_ids(tris: np.ndarray, tol: float = 1e-4) -> np.ndarray:
    """An id per triangle corner (n x 3); corners closer than ``tol`` share one. Lexsort, not np.unique(axis=0),
    which is an order of magnitude slower on large meshes."""
    q = np.round(tris.reshape(-1, 3) / tol).astype(np.int64)
    order = np.lexsort((q[:, 2], q[:, 1], q[:, 0]))
    sq = q[order]
    new = np.ones(len(sq), bool)
    new[1:] = np.any(sq[1:] != sq[:-1], axis=1)
    ids = np.empty(len(q), np.int64)
    ids[order] = np.cumsum(new) - 1
    return ids.reshape(-1, 3)


def pieces(tris: np.ndarray) -> list[np.ndarray]:
    """Split a mesh into its connected pieces (triangles sharing a vertex), largest first."""
    tris = np.asarray(tris, float)
    if not len(tris):
        return []
    t = _vertex_ids(tris)
    lab = np.arange(int(t.max()) + 1)
    e0, e1 = np.concatenate([t[:, 0], t[:, 1]]), np.concatenate([t[:, 1], t[:, 2]])
    while True:  # min-label propagation along edges, then pointer jumping, until nothing changes
        m = np.minimum(lab[e0], lab[e1])
        new = lab.copy()
        np.minimum.at(new, e0, m)
        np.minimum.at(new, e1, m)
        while not np.array_equal(nxt := new[new], new):
            new = nxt
        if np.array_equal(new, lab):
            break
        lab = new
    _, label = np.unique(lab[t[:, 0]], return_inverse=True)
    order = np.argsort(label, kind="stable")
    cuts = np.flatnonzero(np.diff(label[order])) + 1
    return sorted((tris[g] for g in np.split(order, cuts)), key=len, reverse=True)


def load_mesh(path: Path) -> np.ndarray:
    """Triangles of an STL, OBJ or 3MF (3MF build transforms are not applied)."""
    from uckslice import thumbnails
    data = Path(path).read_bytes()
    ext = Path(path).suffix.lower()
    loader = {".stl": thumbnails._stl, ".obj": thumbnails._obj, ".3mf": thumbnails._3mf}[ext]
    return loader(data).astype(float)


# ------------------------------------------------------------------------------------------------------- swaps
def layer_heights(top: float, layer: float = 0.2, first: float = 0.2) -> np.ndarray:
    """The top of every layer up to ``top``, as Orca prints them (no adaptive layers)."""
    n = max(0, int(math.ceil((top - first) / layer - 1e-9))) + 1
    return first + layer * np.arange(n)


def printed_height(z: float, layer: float = 0.2, first: float = 0.2) -> float:
    """Where a flat surface designed at ``z`` really ends up: the top of the layer whose middle is below ``z``."""
    if z <= first / 2:
        return 0.0
    k = int(math.floor((z - first) / layer + 0.5))
    return first + layer * max(0, k)


def presence(bottom: HeightMap | np.ndarray, top: HeightMap | np.ndarray, zs: np.ndarray) -> np.ndarray:
    """For each layer top in ``zs``: does the part between ``bottom`` and ``top`` have material in that layer?"""
    b = np.asarray(getattr(bottom, "z", bottom), float).ravel()
    t = np.asarray(getattr(top, "z", top), float).ravel()
    ok = np.isfinite(b) & np.isfinite(t) & (t > b)
    b, t = b[ok], t[ok]
    if not len(b):
        return np.zeros(len(zs), bool)
    # a layer [z-h, z] holds material where bottom < z - h/2 < top (slicing at the layer's middle)
    h = np.diff(np.concatenate([[0.0], zs]))
    mid = zs - h / 2
    bs, ts = np.sort(b), np.sort(t)
    # count columns with b < mid minus those with t <= mid; > 0 means some column spans mid
    started = np.searchsorted(bs, mid, side="left")
    ended = np.searchsorted(ts, mid, side="right")
    return (started - ended) > 0


def per_layer_swaps(present: dict[str, np.ndarray]) -> int:
    """Manual filament swaps when every layer prints all its colours (single-extruder multi-material, M600 per
    change), with the colour already loaded printed first on each layer."""
    names = list(present)
    n = len(next(iter(present.values()))) if present else 0
    current, swaps = None, 0
    for k in range(n):
        here = [c for c in names if present[c][k]]
        if not here:
            continue
        if current is None:
            current = here[0]
        swaps += len(here) - (1 if current in here else 0)
        current = here[-1] if len(here) > 1 or current not in here else current
    return swaps


# ------------------------------------------------------------------------------------------------------- generation
# One OrcaSlicer slice of base + overlays (one object, one part per colour, write_3mf) gives every colour on the same
# layer grid, interleaved per layer with a tool change wherever two colours share a layer. make_phased_program()
# turns that into colour phases: all of colour 1, one swap, all of colour 2, ... Each overlay's first layer then lands
# exactly on the terraces the base left, as in the interleaved print, only later. Orca must be told to emit only a
# marker at a tool change (machine "change_filament_gcode": TOOLCHANGE_MARKER) and to retract by the normal length
# there ("retract_length_toolchange" = "retraction_length").
TOOLCHANGE_MARKER = "; OVERPRINT_TOOLCHANGE [next_extruder]"
_STATE = re.compile(r"^(M104|M106|M107|M220|M221|SET_VELOCITY_LIMIT|M204)\b")
_LAYER_COMMENT = re.compile(r"^;(LAYER_CHANGE|Z:|HEIGHT:)")

# A colour swap, after parking above the part: "; OVERPRINT_SWAP <part> <filament>" for people reading the file, then
# uckprint's swap command (uckprint v0.7.0), the same line on every printer: FILAMENT_SWAP COLOR=<name>, the name
# [A-Za-z0-9_-]+. uckprint pauses the job there (pause_resume keeps the position: no SAVE_GCODE_STATE, no M600), shows
# job.filament_swap {color, index, count}, allows extruding while paused for loading and purging, and resumes.
SWAP_MARKER = "; OVERPRINT_SWAP"
SWAP_COMMAND = "FILAMENT_SWAP"


def swap_colour(part: str, filament: str) -> str:
    """The COLOR of a swap: part and filament, anything outside [A-Za-z0-9_-] replaced by '-' (water-PLA_blue)."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", f"{part.strip()}-{filament.strip()}")
# Park for the swap: the Ender 5 homes to the back right, where uckprint's TIMELAPSE_FRAME macro parks too (X/Y max 235);
# the A350 park is a guess at the front left (UNVERIFIED). The purge after loading falls there.
PARK = {"ender5": (235.0, 235.0), "a350": (5.0, 5.0)}


@dataclass
class Chunk:
    tool: int
    layer: int
    z: float
    height: float
    lines: list[str]
    state: list[str]  # the fan/temperature/speed lines in force where the chunk started


@dataclass
class Sliced:
    header: list[str]
    chunks: list[Chunk]
    footer: list[str]

    def tools(self) -> list[int]:
        seen: list[int] = []
        for c in self.chunks:
            if c.tool not in seen and any(_is_extrusion(ln) for ln in c.lines):
                seen.append(c.tool)
        return seen


def _is_extrusion(line: str) -> bool:
    code = line.split(";", 1)[0]
    if not code.startswith(("G1", "G2", "G3", "G0")):
        return False
    w = _words(code[2:])
    return w.get("E", 0.0) > 0 and ("X" in w or "Y" in w)


def split_tools(gcode: str) -> Sliced:
    """Split an Orca program into header, per-layer per-tool chunks, and footer."""
    lines = gcode.splitlines()
    first = next(i for i, ln in enumerate(lines) if ln.startswith(";LAYER_CHANGE"))
    last_custom = max(i for i, ln in enumerate(lines) if ln.startswith(";TYPE:Custom"))
    end = last_custom
    while end > first and lines[end - 1].startswith(("M106 S0", "M107")):
        end -= 1
    header, body, footer = lines[:first], lines[first:end], lines[end:]
    tool = 0
    for ln in header:
        if re.fullmatch(r"T\d+", ln.strip()):
            tool = int(ln.strip()[1:])
    state: dict[str, str] = {}
    for ln in header:
        m = _STATE.match(ln)
        if m:
            state[m.group(1).replace("M107", "M106")] = ln
    chunks: list[Chunk] = []
    layer, z, h = -1, 0.0, 0.0
    cur: Chunk | None = None
    skipping = False
    for ln in body:
        s = ln.strip()
        if s.startswith(";LAYER_CHANGE"):
            layer += 1
            cur = None
            continue
        if s.startswith(";Z:"):
            z = float(s[3:])
            continue
        if s.startswith(";HEIGHT:"):
            h = float(s[8:])
            continue
        if s.startswith("; filament end gcode") or s.startswith("; OVERPRINT_TOOLCHANGE"):
            skipping = True
            continue
        if re.fullmatch(r"T\d+", s):
            tool = int(s[1:])
            cur = None
            continue
        m = _STATE.match(s)
        if skipping:
            if m:
                state[m.group(1).replace("M107", "M106")] = s
            if s.startswith("; filament start gcode"):
                skipping = False
            continue
        if cur is None:
            cur = Chunk(tool, layer, z, h, [], list(state.values()))
            chunks.append(cur)
        if m:
            state[m.group(1).replace("M107", "M106")] = s
        cur.lines.append(ln)
    return Sliced(header, [c for c in chunks if c.lines], footer)


def _e_profile(lines: list[str]) -> tuple[int | None, float]:
    """Index of the first retraction (E < 0 with no XY) before any extrusion, and the filament retracted at the end
    (sum of E after the last extrusion; positive = retracted)."""
    first_retract = None
    last_ext = -1
    for i, ln in enumerate(lines):
        if _is_extrusion(ln):
            last_ext = i
    for i, ln in enumerate(lines):
        if i > last_ext and last_ext >= 0:
            break
        code = ln.split(";", 1)[0]
        if code.startswith("G1"):
            w = _words(code[2:])
            if "E" in w and w["E"] < 0 and "X" not in w and "Y" not in w:
                first_retract = i
                break
            if _is_extrusion(ln):
                break
    tail = 0.0
    for ln in lines[last_ext + 1:]:
        code = ln.split(";", 1)[0]
        if code.startswith(("G1", "G0")):
            tail -= _words(code[2:]).get("E", 0.0)
    return first_retract, tail


def _own_temps(lines: list[str], tool: int) -> list[str]:
    """Orca addresses each filament as a tool (M104 S210 T1, and preheats the next one). On one hotend only the
    phase's own filament counts, without the T word: Klipper rejects T1 on a printer with one extruder."""
    out = []
    for ln in lines:
        m = re.match(r"^(M10[49])\s+(.*?)\bT(\d+)\b(.*)$", ln)
        if m:
            if int(m.group(3)) != tool or "preheat" in ln:
                continue
            ln = f"{m.group(1)} {m.group(2).strip()}{m.group(4)}".rstrip()
        out.append(ln)
    return out


def heightmap_from_moves(moves: list[Move], frame: HeightMap, width: float = 0.45) -> HeightMap:
    """What a printed program leaves on the bed: every extrusion swept by its line width, at its Z."""
    acc = np.full(frame.shape, NEG)
    ext = [m for m in moves if m.extruding]
    x, y, z, _ = _sample_moves(ext, frame.res / 2)
    r = int(math.ceil(width / 2 / frame.res))
    for dj in range(-r, r + 1):
        for di in range(-r, r + 1):
            if (abs(dj) - 0.5) ** 2 + (abs(di) - 0.5) ** 2 > (width / 2 / frame.res) ** 2 and (dj or di):
                continue
            _splat(acc, frame, np.stack([x + di * frame.res, y + dj * frame.res, z], -1), 1.0)
    out = np.where(np.isfinite(acc), acc, 0.0)
    return frame.like(out)


def lift_travels(lines: list[str], env: Envelope, pos: list[float], margin: float = 1.0, trigger: float = 0.05,
                 z_feed: float = 300.0) -> tuple[list[str], int, list[float]]:
    """Rewrite travel moves that would come closer than ``trigger`` to the part: up to ``margin`` above everything
    under the path, across, down again. (A travel 0.2 mm over the layer below is normal; one through a hill is not.)
    Returns the new lines, how many travels were lifted, and the position at the end; ``pos`` = [x, y, z] at the
    start."""
    out: list[str] = []
    lifted = 0
    x, y, z = pos
    absolute = True
    for ln in lines:
        code = ln.split(";", 1)[0].strip()
        head = code.split()[0].upper() if code else ""
        if head == "G90":
            absolute = True
        elif head == "G91":
            absolute = False
        if head not in ("G0", "G1") or not absolute:
            out.append(ln)
            continue
        w = _words(code[len(head):])
        nx, ny, nz = w.get("X", x), w.get("Y", y), w.get("Z", z)
        moving = abs(nx - x) + abs(ny - y) > 1e-9
        if moving and "E" not in w:
            d = math.hypot(nx - x, ny - y)
            n = max(1, int(math.ceil(d / (env.hm.res / 2))))
            t = np.linspace(0, 1, n + 1)
            need = env.at(x + t * (nx - x), y + t * (ny - y))
            zpath = z + t * (nz - z)
            if np.any(zpath - need < trigger):
                safe = round(float(np.max(need)) + margin, 3)
                safe = max(safe, z, nz)
                f = w.get("F")
                out.append(f"G1 Z{safe:.3f} F{z_feed:.0f} ; overprint: lift over the part")
                out.append(f"G1 X{nx:.3f} Y{ny:.3f}" + (f" F{f:.0f}" if f else ""))
                if nz < safe:
                    out.append(f"G1 Z{nz:.3f} F{z_feed:.0f}")
                lifted += 1
                x, y, z = nx, ny, nz
                continue
        out.append(ln)
        x, y, z = nx, ny, nz
    return out, lifted, [x, y, z]


@dataclass
class Phase:
    tool: int
    report: Report | None  # None for the first phase (nothing on the bed yet)
    lifted: int = 0
    layers: int = 0


def make_phased_program(gcode: str, toolhead: Toolhead, printer: str = "ender5", order: list[int] | None = None,
                        res: float = 0.25, margin: float = 1.0, line_width: float = 0.45,
                        z_feed: float = 300.0, on_bed: HeightMap | None = None,
                        labels: dict[int, tuple[str, str]] | None = None) -> tuple[str, list[Phase]]:
    """Reorder an Orca multi-colour program into colour phases with one swap each, check every overlay phase against
    what the phases before it left on the bed, and lift travels that would cross the part.

    If any phase's report is not ``ok``, that colour cannot be printed onto the part with this toolhead: print it
    separately and glue it in place (each report's regions say where). ``on_bed``: what else is on the bed already
    (e.g. a part from an earlier job, or the base mesh rasterised); its grid is then used for every check.
    ``labels``: tool -> (part, filament), for the swap marker.
    """
    sl = split_tools(gcode)
    if not any(ln.split(";")[0].strip() == "M83" for ln in sl.header):
        raise ValueError("reordering needs relative extrusion (M83, Orca's use_relative_e_distances)")
    mode = ["G90", "M83"]
    tools = order or sl.tools()
    retract_restore = "F2400"
    all_moves = parse_gcode(gcode)
    xs = [m.x1 for m in all_moves if m.extruding] + [m.x0 for m in all_moves if m.extruding]
    ys = [m.y1 for m in all_moves if m.extruding] + [m.y0 for m in all_moves if m.extruding]
    frame = on_bed if on_bed is not None else HeightMap.grid(min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2, res)
    park = PARK.get(printer, (5.0, 5.0))
    # no tool numbers on a one-hotend printer: Klipper has no T0/T1 commands (Orca selects the first filament in the
    # header of a multi-filament slice); the marker is Orca's change_filament_gcode
    marker = TOOLCHANGE_MARKER.split(" [")[0]
    out = [ln for ln in sl.header if not re.fullmatch(r"T\d+", ln.strip()) and not ln.startswith(marker)]
    phases: list[Phase] = []
    printed: list[str] = []  # everything printed so far (for the height map of the part)
    for p, tool in enumerate(tools):
        mine = [c for c in sl.chunks if c.tool == tool]
        body: list[str] = []
        state = 0.0  # filament retracted now (mm)
        for c in mine:
            lines = list(c.lines)
            first_retract, tail = _e_profile(lines)
            if state > 1e-6:
                if first_retract is not None:
                    e = _words(lines[first_retract].split(";", 1)[0][2:])["E"] + state
                    lines[first_retract] = (f"G1 E{e:.5f} {retract_restore} ; overprint: already retracted"
                                            if abs(e) > 1e-6 else "; overprint: already retracted")
                else:
                    lines.insert(0, f"G1 E{state:.5f} {retract_restore} ; overprint: undo the tool-change retraction")
            body += [";LAYER_CHANGE", f";Z:{c.z:g}", f";HEIGHT:{c.height:g}",
                     *_own_temps([*c.state, *lines], tool)]
            state = tail
        if p == 0:
            out += body
            phases.append(Phase(tool, None, 0, len(mine)))
        else:
            base = heightmap_from_moves(parse_gcode("\n".join(mode + printed)), frame, line_width)
            if on_bed is not None:
                base = base.union(on_bed)
            env = envelope(base, toolhead)
            safe = env.safe_z(margin + 2.0)
            part, fil = (labels or {}).get(tool, (f"colour{p + 1}", f"filament{tool + 1}"))
            out += [f"; ===== overprint: colour {p + 1} (filament {tool + 1}) onto the part =====",
                    "G91", "G1 Z2 F300 ; off the part", "G90",
                    f"G1 Z{safe:.2f} F{z_feed:.0f} ; above the whole part",
                    f"G1 X{park[0]:.1f} Y{park[1]:.1f} F6000 ; park clear of the part",
                    f"{SWAP_MARKER} {_token(part)} {_token(fil)}", f"{SWAP_COMMAND} COLOR={swap_colour(part, fil)}",
                    f"G1 X{park[0]:.1f} Y{park[1]:.1f} Z{safe:.2f} F6000 ; back at the park position, above the part"]
            body, lifted, _ = lift_travels(body, env, [park[0], park[1], safe], margin, z_feed=z_feed)
            rep = check_gcode(env, "\n".join(mode + body), margin=0.0)
            shift = len(out) - len(mode)  # report lines as lines of the finished program
            for r in rep.regions + rep.travel_regions:
                r.lines = (r.lines[0] + shift, r.lines[1] + shift)
            phases.append(Phase(tool, rep, lifted, len(mine)))
            out += body
        printed += body
    out += sl.footer
    return "\n".join(out) + "\n", phases


def _token(s: str) -> str:
    """One word for a G-code comment field."""
    return re.sub(r"[^A-Za-z0-9_.+-]+", "_", s.strip()) or "_"


def shift_z(gcode: str, dz: float) -> str:
    """Move a program sliced as if on the bed up by ``dz`` (only for an overlay with a flat underside, e.g. a pocket
    floor; use printed_height() for dz, so it lands on a real layer top). Start/end G-code must be replaced."""
    out = []
    for ln in gcode.splitlines():
        code, sep, comment = ln.partition(";")
        if re.match(r"^\s*G[0-3]\b", code) and "Z" in code.upper():
            code = re.sub(r"Z\s*([-+]?(?:\d+\.?\d*|\.\d+))", lambda m: f"Z{float(m.group(1)) + dz:.3f}", code)
        out.append(code + sep + comment)
    return "\n".join(out) + "\n"
