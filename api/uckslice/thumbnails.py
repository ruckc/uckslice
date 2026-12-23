"""Catalog thumbnails: a small shaded picture of each model, made on the server and cached per file hash.

3D models (STL, OBJ, 3MF; STEP and AMF through meshconv) are drawn from the front-left above, like the 3D view,
flat-shaded with the painter's algorithm (numpy for the maths, Pillow for the pixels). Raster designs are scaled
down; SVG designs need no thumbnail (the browser draws the file). Cached as PNG in <data>/catalog/.thumbs/."""
import io
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import meshconv

SIZE = 256
MAX_TRIS = 400_000
COLOR = np.array([232, 163, 61], dtype=np.float32)  # the 3D view's model colour
BG = (0, 0, 0, 0)


class ThumbError(Exception):
    pass


# ---------------------------------------------------------------- loading
def _stl(data: bytes) -> np.ndarray:
    if len(data) >= 84:
        n = struct.unpack("<I", data[80:84])[0]
        if len(data) == 84 + 50 * n:  # binary
            rec = np.frombuffer(data, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]),
                                count=n, offset=84)
            return rec["v"].astype(np.float32)
    nums = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
    v = np.array(nums, dtype=np.float32) if nums else np.zeros((0, 3), np.float32)
    return v[: len(v) // 3 * 3].reshape(-1, 3, 3)


def _obj(data: bytes) -> np.ndarray:
    verts, tris = [], []
    for line in data.decode("utf-8", "replace").splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == "v" and len(p) >= 4:
            verts.append([float(x) for x in p[1:4]])
        elif p[0] == "f" and len(p) >= 4:
            idx = [int(x.split("/")[0]) for x in p[1:]]
            idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
            tris += [(idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1)]
    if not verts or not tris:
        return np.zeros((0, 3, 3), np.float32)
    return np.asarray(verts, np.float32)[np.asarray(tris)]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _3mf(data: bytes) -> np.ndarray:
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            if not name.lower().endswith(".model"):
                continue
            root = ET.fromstring(z.read(name))
            for mesh in (e for e in root.iter() if _local(e.tag) == "mesh"):
                v = np.array([[float(e.get("x")), float(e.get("y")), float(e.get("z"))]
                              for e in mesh.iter() if _local(e.tag) == "vertex"], np.float32)
                t = np.array([[int(e.get("v1")), int(e.get("v2")), int(e.get("v3"))]
                              for e in mesh.iter() if _local(e.tag) == "triangle"], np.int64)
                if len(v) and len(t):
                    out.append(v[t])
    return np.concatenate(out) if out else np.zeros((0, 3, 3), np.float32)


def load_triangles(path: Path, data_dir: Path | None = None, sha256: str | None = None) -> np.ndarray:
    ext = path.suffix.lower()
    if meshconv.needs_conversion(path.name):
        path = meshconv.cached_stl(data_dir, sha256, path) if data_dir and sha256 else _convert_tmp(path)
        ext = ".stl"
    data = path.read_bytes()
    if ext == ".stl":
        return _stl(data)
    if ext == ".obj":
        return _obj(data)
    if ext == ".3mf":
        return _3mf(data)
    raise ThumbError(f"no thumbnail for {ext}")


def _convert_tmp(path: Path) -> Path:
    import tempfile
    out = Path(tempfile.mkdtemp(prefix="uckslice-thumb-")) / (path.stem + ".stl")
    meshconv.to_stl(path, out)
    return out


# ---------------------------------------------------------------- drawing
def render(tris: np.ndarray, size: int = SIZE) -> Image.Image:
    tris = tris[np.isfinite(tris).all(axis=(1, 2))]
    if not len(tris):
        raise ThumbError("the model has no triangles")
    if len(tris) > MAX_TRIS:
        tris = tris[:: len(tris) // MAX_TRIS + 1]
    # view from the front-left, above (the 3D view's default camera): turn about Z, then tilt
    az, el = np.radians(-30.0), np.radians(30.0)
    rz = np.array([[np.cos(az), -np.sin(az), 0], [np.sin(az), np.cos(az), 0], [0, 0, 1]], np.float32)
    rx = np.array([[1, 0, 0], [0, np.cos(el), -np.sin(el)], [0, np.sin(el), np.cos(el)]], np.float32)
    to_cam = rx @ rz
    v = tris.reshape(-1, 3) @ to_cam.T
    # rx rotates Y towards Z: screen x = v.x, screen up = v.z, depth (towards viewer) = -v.y
    sx, sy, depth = v[:, 0], v[:, 2], -v[:, 1]
    lo, hi = np.array([sx.min(), sy.min()]), np.array([sx.max(), sy.max()])
    span = float(max(hi - lo)) or 1.0
    pad = size * 0.06
    k = (size - 2 * pad) / span
    off = (np.array([size, size]) - (hi - lo) * k) / 2
    px = (sx - lo[0]) * k + off[0]
    py = size - ((sy - lo[1]) * k + off[1])
    pts = np.stack([px, py], axis=1).reshape(-1, 3, 2)
    d = depth.reshape(-1, 3).mean(axis=1)
    # flat shading from the face normal (in camera space), lit from the upper left, plus ambient light
    cam = np.stack([sx, sy, depth], axis=1).reshape(-1, 3, 3)
    n = np.cross(cam[:, 1] - cam[:, 0], cam[:, 2] - cam[:, 0])
    ln = np.linalg.norm(n, axis=1)
    keep = ln > 1e-12
    n[keep] /= ln[keep, None]
    light = np.array([-0.4, 0.6, 0.7], np.float32)
    light /= np.linalg.norm(light)
    shade = 0.35 + 0.65 * np.abs(n @ light)  # abs: tolerate inconsistent winding
    colors = np.clip(COLOR[None, :] * shade[:, None], 0, 255).astype(np.uint8)
    order = np.argsort(d)  # far to near
    img = Image.new("RGBA", (size, size), BG)
    draw = ImageDraw.Draw(img)
    for i in order:
        if not keep[i]:
            continue
        c = tuple(int(x) for x in colors[i])
        p = pts[i]
        draw.polygon([(p[0, 0], p[0, 1]), (p[1, 0], p[1, 1]), (p[2, 0], p[2, 1])], fill=c, outline=c)
    return img


def raster_thumbnail(path: Path, size: int = SIZE) -> Image.Image:
    with Image.open(path) as im:
        im = im.convert("RGBA")
        im.thumbnail((size, size))
        return im.copy()


def cached_thumbnail(data_dir: Path, sha256: str, path: Path, kind: str) -> Path:
    """PNG thumbnail of a catalog file (made on first use)."""
    out = data_dir / "catalog" / ".thumbs" / f"{sha256}.png"
    if out.is_file():
        return out
    if kind == "raster":
        img = raster_thumbnail(path)
    elif kind == "mesh":
        try:
            img = render(load_triangles(path, data_dir, sha256))
        except (meshconv.MeshError, ValueError, KeyError, ET.ParseError, zipfile.BadZipFile) as e:
            raise ThumbError(str(e))
    else:
        raise ThumbError(f"no thumbnail for {kind} files")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".tmp.png")
    img.save(tmp, "PNG", optimize=True)
    tmp.replace(out)
    return out
