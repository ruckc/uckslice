"""Pass/fail of overprinting real terrainprint tiles (overprint variant: water and roads raised onto the surface).

Research script for docs/overprint.md, not part of the app. Run it in the API image with the repo at /w and scipy on
/s/pylib (pip install --target), on tile folders written by build.mts:
    python -I analyse.py OUT_DIR TILE_DIR... > results.jsonl
"""
import json, sys, time
from dataclasses import replace
from pathlib import Path
sys.path.insert(0, "/w/api")
sys.path.append("/s/pylib")
import numpy as np
from scipy import ndimage
from PIL import Image, ImageDraw
from uckslice import overprint as op

RES, FILM, FIRST = 0.25, 0.6, 0.2
EDGE = 0.5  # the nozzle touching an edge by at most this: a chamfer on that edge in the export fixes it
E5 = op.ENDER5_MICROSWISS_NG


def longer_nozzle(th, dz=3.0):
    """Every solid above the nozzle cone raised by dz (the hex grows down with it)."""
    out = []
    for s in th.solids:
        if s.name == "nozzle_cone":
            out.append(s)
        elif s.name == "nozzle_hex":
            out.append(s)  # starts where the cone ends, now reaches dz higher
            out[-1] = replace(s, z_top=s.z_top + dz)
        else:
            out.append(replace(s, z=s.z + dz))
    return replace(th, name=th.name + f", nozzle +{dz:g} mm", solids=tuple(out))


HEADS = {
    "ender5-duct": E5,
    "ender5-noduct": E5.without("duct"),
    "a350": op.SNAPMAKER_A350_SINGLE,
    "ender5-longnozzle": longer_nozzle(E5),
    "ender5-lowduct": E5.with_solid("duct", z=7.0, x0=-20, x1=20, y0=-20, y1=20),
}
PICTURE = ("ender5-duct", "ender5-noduct", "a350")
COLOURS = {"pass": (40, 170, 60), "edge": (190, 220, 40), "duct": (220, 30, 30), "heater_block": (255, 140, 0), "carriage": (150, 60, 200),
           "nozzle_cone": (230, 0, 160), "nozzle_hex": (255, 90, 180), "gantry": (120, 0, 0)}


def raster(path, kind, frame):
    return op.HeightMap.from_triangles(op.load_mesh(path), RES, kind, frame=frame)


def load(tile: Path):
    meta = json.loads((tile / "model.json").read_text())
    W, H = meta["size"][0], meta["size"][1]
    frame = op.HeightMap.grid(0, 0, W, H, RES)
    land = raster(tile / "land-A1.stl", "top", frame).z
    S = land.copy()
    layers = {}
    for kind in ("water", "road"):
        p = tile / f"{kind}-A1.stl"
        if p.exists():
            bot = raster(p, "bottom", frame).z
            top = raster(p, "top", frame).z
            m = np.isfinite(bot)
            S[m] = np.maximum(S[m], top[m])
            layers[kind] = m
    p = tile / "building-A1.stl"
    if p.exists():
        bot = raster(p, "bottom", frame).z
        m = np.isfinite(bot)
        S[m] = bot[m] + meta["settings"]["buildings"]["socketMm"]  # sits on the ground, no socket
        layers["building"] = m
    return meta, frame, S, layers


def analyse(tile: Path, outdir: Path):
    meta, frame, S, layers = load(tile)
    res = {"tile": tile.name, "relief_mm": float(S.max() - S.min()), "cases": {}}
    order = [k for k in ("water", "road", "building") if k in layers]
    for hname, th in HEADS.items():
        base = S.copy()
        clr = np.full(S.shape, np.nan)
        cul = np.full(S.shape, "", dtype=object)
        case = {}
        for kind in order:
            m = layers[kind]
            env = op.envelope(frame.like(base), th)
            jj, ii = np.nonzero(m)
            x, y = frame.x0 + ii * RES, frame.y0 + jj * RES
            z = base[jj, ii] + FIRST
            c = z - env.at(x, y)
            clr[jj, ii] = c
            bad = c < 0
            if bad.any():
                cul[jj[bad], ii[bad]] = env.culprit(x[bad], y[bad])
            cc = cul[jj, ii].astype(str)
            edge = bad & np.char.startswith(cc, "nozzle") & (c >= -EDGE)
            ok = np.zeros(S.shape, bool)
            ok[jj, ii] = ~bad | edge
            lab, n = ndimage.label(m, structure=np.ones((3, 3)))
            whole = ndimage.minimum(ok, lab, index=np.arange(1, n + 1)) if n else np.array([])
            names, counts = np.unique([str(v) for v in cul[jj[bad], ii[bad]]], return_counts=True) if bad.any() else ([], [])
            case[kind] = {"cells": int(m.sum()), "pass_share": float((~bad).mean()),
                          "pass_with_chamfer": float((~bad | edge).mean()), "pieces": int(n),
                          "pieces_pass": int(np.sum(whole > 0)), "min_clearance": float(c.min()),
                          "culprits": {str(k): int(v) for k, v in zip(names, counts)}}
            base = base.copy()
            if kind != "building":
                base[m] = base[m] + FILM
        res["cases"][hname] = case
        if hname in PICTURE:
            picture(S, layers, clr, cul, outdir / f"{tile.name}-{hname}.png", f"{tile.name}  {th.name}", case)
    return res


def picture(S, layers, clr, cul, path, title, case):
    # hillshade, north up
    gy, gx = np.gradient(S, RES)
    shade = np.clip(0.75 + (-gx - gy) * 0.35, 0.2, 1.0)
    rgb = np.stack([shade * 200] * 3, -1)
    for kind in layers:
        m = layers[kind]
        for name, col in COLOURS.items():
            if name not in ("pass", "edge"):
                rgb[m & (cul == name)] = col
        rgb[m & (clr >= 0)] = COLOURS["pass"]
        rgb[m & (clr < 0) & (clr >= -EDGE) & ((cul == "nozzle_cone") | (cul == "nozzle_hex"))] = COLOURS["edge"]
    img = Image.fromarray(np.flipud(rgb).astype(np.uint8)).resize((round(S.shape[1] * RES / 0.25), round(S.shape[0] * RES / 0.25)), Image.NEAREST)
    pad = 150
    canvas = Image.new("RGB", (img.width, img.height + pad), "white")
    canvas.paste(img, (0, pad))
    d = ImageDraw.Draw(canvas)
    d.text((8, 6), title, fill="black")
    lines = []
    for kind, v in case.items():
        lines.append(f"{kind}: {100 * v['pass_share']:.0f}% passes, {100 * v['pass_with_chamfer']:.0f}% with edge chamfers, "
                     f"{v['pieces_pass']}/{v['pieces']} pieces whole, min clearance {v['min_clearance']:.1f} mm")
    for k, ln in enumerate(lines):
        d.text((8, 24 + 14 * k), ln, fill="black")
    x = 8
    for name, col in COLOURS.items():
        label = {"pass": "can overprint", "edge": "nozzle grazes an edge <=0.5 mm (chamfer)"}.get(name, f"glue: {name}")
        d.rectangle([x, 96, x + 12, 108], fill=col)
        d.text((x + 16, 96), label, fill="black")
        x += 22 + 7 * len(label)
        if x > canvas.width - 120:
            x = 8
    d.text((8, 120), "grey: land (no overlay). 1 px = 0.25 mm. North up.", fill="black")
    canvas.save(path)


if __name__ == "__main__":
    outdir = Path(sys.argv[1])
    outdir.mkdir(parents=True, exist_ok=True)
    allres = []
    for t in sys.argv[2:]:
        t0 = time.time()
        r = analyse(Path(t), outdir)
        r["seconds"] = time.time() - t0
        print(json.dumps(r), flush=True)
        allres.append(r)
