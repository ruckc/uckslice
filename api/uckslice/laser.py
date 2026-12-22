"""Laser G-code generator: SVG vectors and raster images to laser moves.

Vectors become G0 travel + M3 (laser on) + G1 cuts + M5 (off) per path, repeated for each pass.
Raster images become left/right scan lines; each run of equal power is one M3 S<power> + G1.
Coordinates are millimetres with Y up (the SVG's Y axis is flipped), relative to the laser's work origin: the point
set on the machine before the job (Snapmaker: jog the head there and set it as origin). `anchor` says where the
design sits on that origin: its centre (default) or its bottom-left corner. Only the design's size is checked against
the work area; where it lands on the bed depends on the origin. Nothing here talks to a printer.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass

Point = tuple[float, float]
Polyline = list[Point]

PX_TO_MM = 25.4 / 96  # svgelements reports user units at 96 ppi


class LaserError(ValueError):
    pass


@dataclass(frozen=True)
class LaserParams:
    power_pct: float = 50.0  # 0-100
    speed: float = 1000.0  # mm/min while lasing
    passes: int = 1
    travel_speed: float = 3000.0  # mm/min
    s_max: int = 255  # firmware S value for 100 %
    z: float | None = None  # focus height; None leaves Z alone
    # raster only
    line_interval: float = 0.1  # mm between scan lines
    levels: int = 0  # 0 = greyscale power, 2+ = quantise (2 = threshold)

    def check(self) -> None:
        if not 0 <= self.power_pct <= 100:
            raise LaserError("power_pct must be 0-100")
        if self.speed <= 0 or self.travel_speed <= 0:
            raise LaserError("speeds must be positive")
        if not 1 <= self.passes <= 50:
            raise LaserError("passes must be 1-50")
        if not 0.02 <= self.line_interval <= 2:
            raise LaserError("line_interval must be 0.02-2 mm")
        if self.levels == 1 or self.levels < 0:
            raise LaserError("levels must be 0 or at least 2")

    def s(self, frac: float = 1.0) -> int:
        return round(self.s_max * self.power_pct / 100 * max(0.0, min(1.0, frac)))


# ---------------------------------------------------------------- SVG -> polylines


def svg_polylines(data: bytes, tolerance: float = 0.05) -> list[Polyline]:
    """Every visible shape of an SVG as polylines in mm, Y up, curves flattened to `tolerance` mm."""
    try:
        from svgelements import SVG, Close, Line, Move, Path, Shape
    except ImportError as e:  # pragma: no cover
        raise LaserError("svgelements is not installed") from e
    try:
        svg = SVG.parse(io.BytesIO(data), reify=True, ppi=96)
    except Exception as e:  # svgelements raises assorted errors on bad XML
        raise LaserError(f"not a readable SVG: {e}") from e
    out: list[Polyline] = []
    for el in svg.elements():
        if not isinstance(el, Shape):
            continue
        if el.values.get("visibility") == "hidden" or el.values.get("display") == "none":
            continue
        path = el if isinstance(el, Path) else Path(el)
        cur: Polyline = []
        for seg in path:
            if isinstance(seg, Move):
                if len(cur) > 1:
                    out.append(cur)
                cur = [(seg.end.x, seg.end.y)]
            elif isinstance(seg, (Line, Close)):
                if seg.start is None or seg.end is None:
                    continue
                if not cur:
                    cur = [(seg.start.x, seg.start.y)]
                cur.append((seg.end.x, seg.end.y))
            else:
                length_mm = seg.length(error=1e-3) * PX_TO_MM
                n = max(2, math.ceil(length_mm / max(tolerance, 1e-3)))
                n = min(n, 2000)
                if not cur:
                    p = seg.point(0)
                    cur = [(p.x, p.y)]
                for i in range(1, n + 1):
                    p = seg.point(i / n)
                    cur.append((p.x, p.y))
        if len(cur) > 1:
            out.append(cur)
    # px -> mm, flip Y
    polys = [[(x * PX_TO_MM, -y * PX_TO_MM) for x, y in pl] for pl in out]
    polys = [_dedupe(p) for p in polys]
    polys = [p for p in polys if len(p) > 1]
    if not polys:
        raise LaserError("the SVG has no drawable paths")
    return polys


def _dedupe(pl: Polyline) -> Polyline:
    res: Polyline = []
    for p in pl:
        if not res or abs(p[0] - res[-1][0]) > 1e-6 or abs(p[1] - res[-1][1]) > 1e-6:
            res.append(p)
    return res


def bounds(polys: list[Polyline]) -> tuple[float, float, float, float]:
    xs = [x for pl in polys for x, _ in pl]
    ys = [y for pl in polys for _, y in pl]
    return min(xs), min(ys), max(xs), max(ys)


ANCHORS = ("center", "bottom-left")


def place_polylines(
    polys: list[Polyline],
    area: tuple[float, float],
    anchor: str = "center",
    rot_z: float = 0.0,
    scale: float = 1.0,
) -> list[Polyline]:
    """Scale, rotate about Z (degrees) and put the design on the work origin by `anchor`; refuse a design larger
    than the work area."""
    if scale <= 0:
        raise LaserError("scale must be positive")
    c, s = math.cos(math.radians(rot_z)), math.sin(math.radians(rot_z))
    x0, y0, x1, y1 = bounds(polys)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    turned = [
        [(((px - cx) * c - (py - cy) * s) * scale, ((px - cx) * s + (py - cy) * c) * scale) for px, py in pl]
        for pl in polys
    ]
    tx0, ty0, tx1, ty1 = bounds(turned)
    _check_size(tx1 - tx0, ty1 - ty0, area)
    dx, dy = _anchor_shift(anchor, tx0, ty0, tx1, ty1)
    return [[(px + dx, py + dy) for px, py in pl] for pl in turned]


def _anchor_shift(anchor: str, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float]:
    if anchor == "center":
        return -(x0 + x1) / 2, -(y0 + y1) / 2
    if anchor == "bottom-left":
        return -x0, -y0
    raise LaserError(f"anchor must be one of {', '.join(ANCHORS)}")


def _check_size(w: float, h: float, area: tuple[float, float]) -> None:
    if w > area[0] + 0.5 or h > area[1] + 0.5:
        raise LaserError(f"the design is {w:.1f} x {h:.1f} mm, larger than the {area[0]:g} x {area[1]:g} mm work area")


# ---------------------------------------------------------------- G-code


def _header(params: LaserParams, kind: str, b: tuple[float, float, float, float], anchor: str) -> list[str]:
    x0, y0, x1, y1 = b
    lines = [
        ";uckslice laser",
        ";tool: laser",
        f";mode: {kind}",
        f";origin: work origin, design {anchor}",
        f";power_pct: {params.power_pct:g}",
        f";speed: {params.speed:g}",
        f";passes: {params.passes}",
        f";bounds: {x0:.2f},{y0:.2f},{x1:.2f},{y1:.2f}",
        "G21",
        "G90",
        "M5",
    ]
    if params.z is not None:
        lines.append(f"G0 Z{params.z:.2f} F600")
    return lines


def _f(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") or "0"


def vector_gcode(polys: list[Polyline], params: LaserParams, anchor: str = "center") -> str:
    params.check()
    out = _header(params, "vector", bounds(polys), anchor)
    out.append(f"G0 F{params.travel_speed:g}")
    order = _nearest_order(polys)
    for n in range(params.passes):
        out.append(f";pass {n + 1}")
        for pl in order:
            sx, sy = pl[0]
            out.append(f"G0 X{_f(sx)} Y{_f(sy)} F{params.travel_speed:g}")
            out.append(f"M3 S{params.s()}")
            first = True
            for px, py in pl[1:]:
                out.append(f"G1 X{_f(px)} Y{_f(py)}" + (f" F{params.speed:g}" if first else ""))
                first = False
            out.append("M5")
    out += ["M5", ";end"]
    return "\n".join(out) + "\n"


def _nearest_order(polys: list[Polyline]) -> list[Polyline]:
    """Greedy nearest-start ordering (reversing open paths when their end is closer) to cut travel."""
    left = list(polys)
    res: list[Polyline] = []
    at = (0.0, 0.0)
    while left:
        best, rev, dist = 0, False, math.inf
        for i, pl in enumerate(left):
            d0 = math.dist(at, pl[0])
            d1 = math.dist(at, pl[-1])
            if d0 < dist:
                best, rev, dist = i, False, d0
            if d1 < dist and pl[0] != pl[-1]:
                best, rev, dist = i, True, d1
        pl = left.pop(best)
        pl = pl[::-1] if rev else pl
        res.append(pl)
        at = pl[-1]
    return res


def raster_gcode(
    image: bytes,
    params: LaserParams,
    area: tuple[float, float],
    width_mm: float,
    anchor: str = "center",
) -> str:
    """Engrave a raster image `width_mm` wide (height from the aspect ratio), put on the work origin by `anchor`.

    Dark pixels burn: power fraction = 1 - luminance (alpha counts as white). Scan lines alternate direction.
    """
    params.check()
    try:
        from PIL import Image
    except ImportError as e:  # pragma: no cover
        raise LaserError("Pillow is not installed") from e
    try:
        img = Image.open(io.BytesIO(image))
        img.load()
    except Exception as e:
        raise LaserError(f"not a readable image: {e}") from e
    if width_mm <= 0:
        raise LaserError("width_mm must be positive")
    img = img.convert("RGBA")
    bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
    grey = Image.alpha_composite(bg, img).convert("L")
    height_mm = width_mm * grey.height / grey.width
    _check_size(width_mm, height_mm, area)
    cols = max(1, round(width_mm / params.line_interval))
    rows = max(1, round(height_mm / params.line_interval))
    if cols * rows > 25_000_000:
        raise LaserError("the image is too large at that line interval")
    grey = grey.resize((cols, rows), Image.Resampling.LANCZOS)
    ox, oy = _anchor_shift(anchor, 0, 0, width_mm, height_mm)
    b = (ox, oy, ox + width_mm, oy + height_mm)
    px = grey.load()
    step = width_mm / cols
    out = _header(params, "raster", b, anchor)
    out.append(f";line_interval: {params.line_interval:g}")
    for n in range(params.passes):
        out.append(f";pass {n + 1}")
        for r in range(rows):
            yy = oy + height_mm - (r + 0.5) * (height_mm / rows)  # image row 0 is the top
            levels = [_level(px[c, r], params.levels) for c in range(cols)]
            runs = _runs(levels)
            if not any(lv > 0 for _, _, lv in runs):
                continue
            if r % 2:
                runs = [(e, s, lv) for s, e, lv in reversed(runs)]
            first = True
            for s_i, e_i, lv in runs:
                xs = ox + s_i * step
                xe = ox + e_i * step
                if first:
                    out.append(f"G0 X{_f(xs)} Y{_f(yy)} F{params.travel_speed:g}")
                    first = False
                if lv == 0:
                    out.append("M5")
                    out.append(f"G0 X{_f(xe)} F{params.travel_speed:g}")
                else:
                    out.append(f"M3 S{params.s(lv)}")
                    out.append(f"G1 X{_f(xe)} F{params.speed:g}")
            out.append("M5")
    out += ["M5", ";end"]
    return "\n".join(out) + "\n"


def _level(luma: int, levels: int) -> float:
    dark = 1 - luma / 255
    if levels >= 2:
        dark = round(dark * (levels - 1)) / (levels - 1)
    return 0.0 if dark < 1 / 255 else dark


def _runs(levels: list[float]) -> list[tuple[int, int, float]]:
    """(start, end, level) for runs of equal level; end is exclusive, as a pixel edge."""
    runs: list[tuple[int, int, float]] = []
    start = 0
    for i in range(1, len(levels) + 1):
        if i == len(levels) or levels[i] != levels[start]:
            runs.append((start, i, levels[start]))
            start = i
    # drop blank runs at either end: the head only travels to the first burn and stops after the last
    while runs and runs[-1][2] == 0:
        runs.pop()
    while runs and runs[0][2] == 0:
        runs.pop(0)
    return runs


# ---------------------------------------------------------------- summary (preview and job metadata)
_WORD = re.compile(r"([XYFS])(-?[\d.]+)")


def summarize(gcode: str, max_segments: int = 40_000) -> dict:
    """Walk the G-code: burn segments [x0, y0, x1, y1, power 0-1] for drawing (at most `max_segments`), the burn
    bounds and size, burn and travel lengths, and an estimated time from the feed rates (acceleration ignored)."""
    x = y = 0.0
    feed = {"G0": 3000.0, "G1": 1000.0}
    s_on, s_max = 0, 255
    secs = burn = travel = 0.0
    segs: list[list[float]] = []
    bx0 = by0 = math.inf
    bx1 = by1 = -math.inf
    n_burns = 0
    for line in gcode.splitlines():
        if not line or line[0] == ";":
            continue
        cmd = line.split(" ", 1)[0]
        words = dict(_WORD.findall(line))
        if cmd == "M3":
            s_on = int(float(words.get("S", s_max)))
        elif cmd == "M5":
            s_on = 0
        elif cmd in ("G0", "G1"):
            if "F" in words:
                feed[cmd] = float(words["F"])
            nx, ny = float(words.get("X", x)), float(words.get("Y", y))
            d = math.hypot(nx - x, ny - y)
            if d:
                secs += d / feed[cmd] * 60
                if cmd == "G1" and s_on > 0:
                    burn += d
                    n_burns += 1
                    bx0, by0 = min(bx0, x, nx), min(by0, y, ny)
                    bx1, by1 = max(bx1, x, nx), max(by1, y, ny)
                    if len(segs) < max_segments:
                        segs.append([round(x, 3), round(y, 3), round(nx, 3), round(ny, 3), round(s_on / s_max, 3)])
                else:
                    travel += d
            x, y = nx, ny
    has = n_burns > 0
    return {
        "bounds": [bx0, by0, bx1, by1] if has else None,
        "size_mm": [round(bx1 - bx0, 2), round(by1 - by0, 2)] if has else [0, 0],
        "burn_mm": round(burn, 1),
        "travel_mm": round(travel, 1),
        "estimated_s": round(secs),
        "segments": segs,
        "truncated": n_burns > len(segs),
    }
