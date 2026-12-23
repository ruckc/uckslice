"""Meshes from model formats the browser and the slicer can't read directly.

- STEP (.step/.stp): CAD solids, tessellated with gmsh (bundles OpenCASCADE) in a child process, so a bad file or a
  crash in the C library can't take the API down. The current Orca engine's CLI reads only STL/OBJ/AMF/3MF, so STEP
  models are sliced from this mesh too. Units are normalised to millimetres.
- AMF (.amf, plain or zipped XML): parsed here, for the browser preview (the slicer reads AMF itself).

Converted meshes are binary STL, cached per file hash under <data>/catalog/.mesh/.

Run as a module (python -m uckslice.meshconv SRC DST) it converts one STEP file; that is the child process."""
import io
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

CAD_EXTS = {".step", ".stp"}
CONVERTED_EXTS = CAD_EXTS | {".amf"}
STEP_TIMEOUT = 180
AMF_UNITS = {"millimeter": 1.0, "inch": 25.4, "feet": 304.8, "meter": 1000.0, "micron": 0.001}


class MeshError(Exception):
    pass


def needs_conversion(filename: str) -> bool:
    return Path(filename).suffix.lower() in CONVERTED_EXTS


def write_stl(tris: list[tuple], dst: Path) -> None:
    """Binary STL from triangles of three (x, y, z) points (normals left zero: readers recompute them)."""
    out = io.BytesIO()
    out.write(b"uckslice mesh".ljust(80, b"\0"))
    out.write(struct.pack("<I", len(tris)))
    for a, b, c in tris:
        out.write(struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0))
    dst.write_bytes(out.getvalue())


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def amf_to_stl(src: Path, dst: Path) -> None:
    data = src.read_bytes()
    if data[:2] == b"PK":  # zipped AMF: the first member is the XML
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            if not names:
                raise MeshError("empty AMF archive")
            data = z.read(names[0])
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise MeshError(f"not an AMF file: {e}")
    if _local(root.tag) != "amf":
        raise MeshError("not an AMF file")
    k = AMF_UNITS.get((root.get("unit") or "millimeter").lower(), 1.0)
    tris = []
    for mesh in (e for e in root.iter() if _local(e.tag) == "mesh"):
        verts = []
        for v in (e for e in mesh.iter() if _local(e.tag) == "coordinates"):
            c = {_local(x.tag): float(x.text) for x in v}
            verts.append((c.get("x", 0) * k, c.get("y", 0) * k, c.get("z", 0) * k))
        for t in (e for e in mesh.iter() if _local(e.tag) == "triangle"):
            i = {_local(x.tag): int(x.text) for x in t}
            try:
                tris.append((verts[i["v1"]], verts[i["v2"]], verts[i["v3"]]))
            except (KeyError, IndexError):
                raise MeshError("AMF triangle refers to a missing vertex")
    if not tris:
        raise MeshError("AMF file has no triangles")
    write_stl(tris, dst)


def step_to_stl(src: Path, dst: Path, timeout: int = STEP_TIMEOUT) -> None:
    try:
        p = subprocess.run([sys.executable, "-m", "uckslice.meshconv", str(src), str(dst)], capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise MeshError(f"converting the STEP file took longer than {timeout} s")
    if p.returncode != 0 or not dst.is_file() or dst.stat().st_size <= 84:
        raise MeshError(f"could not read the STEP file: {(p.stderr or p.stdout).strip()[-500:] or p.returncode}")


def to_stl(src: Path, dst: Path) -> None:
    ext = src.suffix.lower()
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".tmp" + dst.suffix)  # gmsh picks the format from the extension
    if ext in CAD_EXTS:
        step_to_stl(src, tmp)
    elif ext == ".amf":
        amf_to_stl(src, tmp)
    else:
        raise MeshError(f"no conversion for {ext}")
    tmp.replace(dst)


def cached_stl(data_dir: Path, sha256: str, src: Path) -> Path:
    """The converted mesh of a catalog file (made on first use)."""
    dst = data_dir / "catalog" / ".mesh" / f"{sha256}.stl"
    if not dst.is_file():
        to_stl(src, dst)
    return dst


def _gmsh_main(src: str, dst: str) -> None:
    import gmsh
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
        gmsh.model.occ.importShapes(src)
        gmsh.model.occ.synchronize()
        if not gmsh.model.getEntities(2):
            raise SystemExit("the STEP file has no surfaces")
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 24)  # elements per full circle on curved faces
        gmsh.option.setNumber("Mesh.Binary", 1)
        gmsh.model.mesh.generate(2)
        gmsh.write(dst)
    finally:
        gmsh.finalize()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: python -m uckslice.meshconv SRC.step DST.stl")
    _gmsh_main(sys.argv[1], sys.argv[2])
