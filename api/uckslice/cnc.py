"""CNC G-code made elsewhere (terrainprint, CAM programs): check it before it reaches a machine, and summarise it.

No toolpath is generated here: the file is the toolpath. `analyze` reads it once, tracking the modal state
(G90/G91, G20/G21, G0-G3, feed, spindle), and reports errors that make it unsafe to run and warnings worth a look:

* no extrusion or heaters (E words, M104/M109/M140/M190): FDM G-code is not a toolpath;
* Z0 is the top of the stock (the origin is zeroed there); the first move is a lift to a safe Z (stock surface
  + `clearance`) before any X/Y move: uckprint lifts to the job's highest Z on pause and cancel;
* the spindle starts with `M3 P<percent>` (Snapmaker firmware: the 50 W module ignores S), followed by a `G4`
  dwell (M3 does not wait for the spindle), before any move below Z0; `M5` stops it;
* every rapid (G0) that moves X/Y is at or above the safe Z, and no rapid goes below it;
* no G28 (homing clears the work offset) and no G53 (machine coordinates ignore the work origin);
* the X/Y extent fits the machine's CNC work area (coordinates are relative to the work origin, so only the size
  can be checked), feed moves stay on the declared stock (which includes any margin for cutting around a part),
  and nothing goes below the stock's bottom (-stock z).

uckprint enforces the G28, spindle-off, M3 P, dwell and depth rules too (422 requirements_mismatch).

Coordinates in the result are millimetres in the job's own frame (relative to the work origin).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

ORIGINS = ("stock-top-center", "stock-top-front-left")  # Z0 on the stock top: uckprint checks Z against it
RAPID_MM_MIN = 3000.0  # G0 speed assumed for the time estimate (Snapmaker 2.0 CNC default travel)
MAX_SEGMENTS = 60_000
MAX_ISSUES = 20  # of each kind; the rest are counted

_WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
_PAREN = re.compile(r"\([^)]*\)")
_HEATERS = {104, 109, 140, 190, 141, 191}


@dataclass
class Stock:
    x: float
    y: float
    z: float


@dataclass
class Result:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bounds: dict | None = None        # {x: [min, max], y: [...], z: [...]} of all moves
    cut_bounds: dict | None = None    # the same for feed moves with the spindle on
    cut_mm: float = 0.0
    rapid_mm: float = 0.0
    estimated_s: int = 0
    lines: int = 0
    spindle_pct_max: float = 0.0
    tool_header: str | None = None    # a `;tool:` header in the file
    segments: list[list[float]] = field(default_factory=list)  # [x0, y0, z0, x1, y1, z1, cut 0|1]
    segments_total: int = 0

    def view(self, with_segments: bool = False) -> dict:
        d = {"ok": not self.errors, "errors": self.errors, "warnings": self.warnings, "bounds_mm": self.bounds,
             "cut_bounds_mm": self.cut_bounds, "size_mm": _size(self.bounds), "cut_mm": round(self.cut_mm, 1),
             "rapid_mm": round(self.rapid_mm, 1), "estimated_s": self.estimated_s, "lines": self.lines,
             "spindle_pct_max": self.spindle_pct_max}
        if with_segments:
            d["segments"] = self.segments
            d["segments_total"] = self.segments_total
        return d


def _size(b: dict | None) -> dict | None:
    return {k: round(v[1] - v[0], 3) for k, v in b.items()} if b else None


class _Issues:
    def __init__(self, out: list[str]):
        self.out, self.counts = out, {}

    def add(self, key: str, msg: str) -> None:
        n = self.counts[key] = self.counts.get(key, 0) + 1
        if n <= 3 and sum(min(c, 3) for c in self.counts.values()) <= MAX_ISSUES:
            self.out.append(msg)

    def close(self) -> None:
        for key, n in self.counts.items():
            if n > 3:
                self.out.append(f"... and {n - 3} more like that ({key})")


class _Box:
    def __init__(self):
        self.lo = [math.inf] * 3
        self.hi = [-math.inf] * 3

    def add(self, p) -> None:
        for i in range(3):
            if p[i] is not None:
                self.lo[i] = min(self.lo[i], p[i])
                self.hi[i] = max(self.hi[i], p[i])

    def view(self) -> dict | None:
        if self.lo[0] == math.inf or self.lo[1] == math.inf:
            return None
        z = [self.lo[2], self.hi[2]] if self.lo[2] != math.inf else [0.0, 0.0]
        return {"x": [round(self.lo[0], 3), round(self.hi[0], 3)], "y": [round(self.lo[1], 3), round(self.hi[1], 3)],
                "z": [round(z[0], 3), round(z[1], 3)]}


def surface_z(origin: str, stock: Stock | None) -> float:
    """Z of the stock's top face in the job's frame: always 0 (the origin is zeroed on the stock top)."""
    return 0.0


def stock_footprint(origin: str, stock: Stock) -> tuple[float, float, float, float]:
    """The stock's X/Y rectangle in the job's frame for the origin convention."""
    if origin.endswith("center"):
        return -stock.x / 2, -stock.y / 2, stock.x / 2, stock.y / 2
    return 0.0, 0.0, stock.x, stock.y


def _arc_points(p0, p1, center, cw: bool, steps_per_mm: float = 1.0):
    """Points along a G2/G3 arc in XY (Z linear), excluding p0."""
    cx, cy = center
    r = math.hypot(p0[0] - cx, p0[1] - cy)
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    a1 = math.atan2(p1[1] - cy, p1[0] - cx)
    sweep = a1 - a0
    if cw and sweep >= -1e-9:
        sweep -= 2 * math.pi
    elif not cw and sweep <= 1e-9:
        sweep += 2 * math.pi
    n = max(2, min(360, int(abs(sweep) * r * steps_per_mm)))
    pts = []
    for i in range(1, n + 1):
        t = i / n
        a = a0 + sweep * t
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a), p0[2] + (p1[2] - p0[2]) * t))
    return pts, abs(sweep) * r


def analyze(text: str, area: tuple[float, float] | None, stock: Stock | None = None,
            origin: str = "stock-top-center", clearance: float = 1.0,
            keep_segments: bool = False, max_depth: float | None = None) -> Result:
    if origin not in ORIGINS:
        raise ValueError(f"origin must be one of {', '.join(ORIGINS)}")
    res = Result()
    err, warn = _Issues(res.errors), _Issues(res.warnings)
    top = surface_z(origin, stock)
    safe = top + clearance
    absolute, scale, motion, feed = True, 1.0, None, None
    spindle_on, dwelled, s_word, p_word = False, False, 0.0, 0.0
    lifted = False  # reached the safe Z
    pos = [None, None, None]  # unknown until the first move on each axis
    allb, cutb = _Box(), _Box()
    seen_move = False
    segs: list[list[float]] = []
    secs = 0.0

    for no, raw in enumerate(text.splitlines(), 1):
        res.lines = no
        line = raw.strip()
        if not line:
            continue
        if line.startswith(";"):
            m = re.match(r";\s*tool\s*:\s*(\S+)", line, re.I)
            if m and res.tool_header is None:
                res.tool_header = m.group(1).lower()
            continue
        code = _PAREN.sub("", line.split(";", 1)[0]).upper()
        if not code.strip():
            continue
        words = _WORD.findall(code)
        if not words:
            continue
        g = [float(v) for k, v in words if k == "G"]
        mcodes = [int(float(v)) for k, v in words if k == "M"]
        vals = {k: float(v) for k, v in words if k not in "GMN"}

        for c in g:
            if c == 90:
                absolute = True
            elif c == 91:
                absolute = False
            elif c == 20:
                scale = 25.4
            elif c == 21:
                scale = 1.0
            elif c in (0, 1, 2, 3):
                motion = int(c)
            elif c == 53:
                err.add("G53", f"line {no}: G53 moves in machine coordinates, ignoring the work origin")
            elif c == 92:
                warn.add("G92", f"line {no}: G92 redefines the work origin mid-file")
            elif c == 28:
                err.add("G28", f"line {no}: G28 homes the machine, which clears the work origin")
            elif c == 4 and spindle_on:
                dwelled = True
        if "E" in vals:
            err.add("extrusion", f"line {no}: E word ({raw.strip()[:40]}): extrusion is not a CNC toolpath")
        for m in mcodes:
            if m in _HEATERS:
                err.add("heater", f"line {no}: M{m} sets a heater: this is FDM G-code, not a CNC toolpath")
            elif m in (3, 4):
                pct = vals.get("P")
                if pct is None:
                    err.add("M3 P", f"line {no}: M{m} needs P<percent 0-100> (the Snapmaker CNC module ignores S)")
                    pct = 100.0 if vals.get("S", s_word) > 0 else 0.0
                elif not 0 <= pct <= 100:
                    err.add("M3 P", f"line {no}: M{m} P{pct:g} is not a percentage 0-100")
                was = spindle_on
                spindle_on = pct > 0
                if spindle_on and not was:
                    dwelled = False
                res.spindle_pct_max = max(res.spindle_pct_max, min(pct, 100.0))
            elif m == 5:
                spindle_on = False
        if "F" in vals:
            feed = vals["F"] * scale

        moving = any(a in vals for a in "XYZ") and not any(c in (4, 10, 28, 53, 92) for c in g) \
            and not (mcodes and motion is None)
        if not moving or motion is None:
            continue
        tgt = list(pos)
        for i, a in enumerate("XYZ"):
            if a in vals:
                v = vals[a] * scale
                if absolute:
                    tgt[i] = v
                elif pos[i] is None:
                    err.add("relative", f"line {no}: relative {a} move before {a} is known")
                    tgt[i] = v
                else:
                    tgt[i] = pos[i] + v
        xy_moves = (tgt[0] != pos[0] or tgt[1] != pos[1])

        if xy_moves and not lifted:
            err.add("start lift", f"line {no}: X/Y move before the first lift to a safe Z (start with e.g. "
                                  f"G0 Z{max(safe, 5):g})")
        if tgt[2] is not None and tgt[2] >= safe - 1e-6:
            lifted = True
        if motion == 0:
            if tgt[2] is None and xy_moves:
                pass  # reported as "start lift"
            elif xy_moves and min(z for z in (pos[2], tgt[2]) if z is not None) < safe - 1e-6:
                lowest = min(z for z in (pos[2], tgt[2]) if z is not None)
                err.add("rapid low", f"line {no}: rapid X/Y move at Z {lowest:g}, below the safe Z {safe:g} "
                                     f"(stock surface {top:g} + {clearance:g} mm)")
            elif not xy_moves and tgt[2] is not None and tgt[2] < safe - 1e-6:
                err.add("rapid plunge", f"line {no}: rapid down to Z {tgt[2]:g}, below the safe Z {safe:g}: "
                                        "feed into the stock with G1")
        if motion in (1, 2, 3):
            low = min((z for z in (pos[2], tgt[2]) if z is not None), default=None)
            if low is not None and low < top - 1e-6:
                if not spindle_on:
                    err.add("spindle off", f"line {no}: cut to Z {low:g} with the spindle off (no M3 P... before it)")
                elif not dwelled:
                    err.add("dwell", f"line {no}: cut below Z0 right after M3: add a dwell (G4 S3) so the spindle "
                                     "reaches speed")
            if feed is None:
                err.add("no feed", f"line {no}: feed move without a feed rate (F)")

        # geometry
        p0 = tuple(pos)
        known0 = None not in p0
        pts = [tuple(tgt)]
        length = 0.0
        if motion in (2, 3) and known0 and None not in tgt:
            if "R" in vals and not ("I" in vals or "J" in vals):
                r = vals["R"] * scale
                dx, dy = tgt[0] - p0[0], tgt[1] - p0[1]
                d = math.hypot(dx, dy)
                if d == 0 or abs(r) < d / 2 - 1e-6:
                    err.add("arc", f"line {no}: arc radius {r:g} too small for its end point")
                    center = ((p0[0] + tgt[0]) / 2, (p0[1] + tgt[1]) / 2)
                else:
                    h = math.sqrt(max(r * r - d * d / 4, 0))
                    mx, my = (p0[0] + tgt[0]) / 2, (p0[1] + tgt[1]) / 2
                    sgn = (1 if motion == 3 else -1) * (1 if r > 0 else -1)
                    center = (mx - sgn * h * dy / d, my + sgn * h * dx / d)
            else:
                center = (p0[0] + vals.get("I", 0) * scale, p0[1] + vals.get("J", 0) * scale)
            pts, arc_len = _arc_points(p0, tuple(tgt), center, cw=motion == 2)
            length = math.hypot(arc_len, tgt[2] - p0[2])
        elif known0 and None not in tgt:
            length = math.dist(p0, tgt)

        for p in pts:
            allb.add(p)
            if motion != 0 and spindle_on:
                cutb.add(p)
        if motion == 0:
            res.rapid_mm += length
            secs += length / RAPID_MM_MIN * 60
        else:
            res.cut_mm += length
            if feed:
                secs += length / feed * 60
        if keep_segments and known0:
            prev = p0
            for p in pts:
                if None not in p:
                    res.segments_total += 1
                    segs.append([round(prev[0], 3), round(prev[1], 3), round(prev[2], 3),
                                 round(p[0], 3), round(p[1], 3), round(p[2], 3), 0 if motion == 0 else 1])
                    prev = p
        seen_move = True
        pos = list(tgt)

    res.estimated_s = int(round(secs))
    res.bounds, res.cut_bounds = allb.view(), cutb.view()
    if not seen_move:
        err.add("empty", "no moves found: is this a G-code toolpath?")
    elif res.cut_bounds is None:
        warn.add("no cuts", "no feed moves with the spindle on")
    if spindle_on:
        warn.add("M5", "the spindle is still on at the end of the file (no M5)")

    # size and stock
    b = res.bounds
    if b and area:
        w, h = b["x"][1] - b["x"][0], b["y"][1] - b["y"][0]
        if w > area[0] + 1e-6 or h > area[1] + 1e-6:
            err.add("area", f"the toolpath is {w:.1f} x {h:.1f} mm, larger than the CNC work area "
                            f"{area[0]:g} x {area[1]:g} mm")
    cb = res.cut_bounds
    if max_depth and b and b["z"][0] < top - max_depth - 1e-6:
        err.add("max depth", f"moves reach Z {b['z'][0]:g}, deeper than this machine's CNC limit of "
                             f"{max_depth:g} mm below the stock top")
    if stock and b:
        if b["z"][0] < top - stock.z - 1e-6:
            err.add("spoilboard", f"moves reach Z {b['z'][0]:g}, below the stock's bottom (Z {top - stock.z:g}): "
                                  "into the spoilboard (declare thicker stock for a through-cut allowance)")
    if cb and stock:
        x0, y0, x1, y1 = stock_footprint(origin, stock)
        e = 0.01
        if cb["x"][0] < x0 - e or cb["x"][1] > x1 + e or cb["y"][0] < y0 - e or cb["y"][1] > y1 + e:
            err.add("off stock", f"cuts reach X {cb['x'][0]:g}..{cb['x'][1]:g}, Y {cb['y'][0]:g}..{cb['y'][1]:g}, "
                                 f"beyond the {stock.x:g} x {stock.y:g} mm stock for origin {origin} (the tool "
                                 "centre must stay on the stock: declare stock that includes the margin)")
        if cb["z"][1] > top + 50:
            warn.add("high", f"feed moves up to Z {cb['z'][1]:g}, far above the stock")
    if keep_segments:
        if len(segs) > MAX_SEGMENTS:
            step = len(segs) / MAX_SEGMENTS
            segs = [segs[int(i * step)] for i in range(MAX_SEGMENTS)]
        res.segments = segs
    err.close()
    warn.close()
    return res
