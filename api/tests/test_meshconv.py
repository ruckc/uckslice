"""Meshes for STEP and AMF models (meshconv): the browser preview and STEP slicing."""
import io
import json
import struct
import zipfile
from pathlib import Path

import pytest

from tests.test_catalog import rc, slice_job, upload  # noqa: F401 (fixture)
from uckslice import meshconv

STEP = (Path(__file__).parent / "fixtures" / "plate.step").read_bytes()  # 40 x 30 x 10 mm plate, 12 mm hole
AMF = b"""<?xml version="1.0"?><amf unit="inch"><object id="0"><mesh><vertices>
<vertex><coordinates><x>0</x><y>0</y><z>0</z></coordinates></vertex>
<vertex><coordinates><x>1</x><y>0</y><z>0</z></coordinates></vertex>
<vertex><coordinates><x>0</x><y>1</y><z>0</z></coordinates></vertex>
<vertex><coordinates><x>0</x><y>0</y><z>1</z></coordinates></vertex></vertices>
<volume><triangle><v1>0</v1><v2>2</v2><v3>1</v3></triangle><triangle><v1>0</v1><v2>1</v2><v3>3</v3></triangle>
<triangle><v1>1</v1><v2>2</v2><v3>3</v3></triangle><triangle><v1>2</v1><v2>0</v2><v3>3</v3></triangle></volume>
</mesh></object></amf>"""


def stl_tris(data: bytes) -> list[tuple]:
    n = struct.unpack("<I", data[80:84])[0]
    assert len(data) == 84 + 50 * n
    return [struct.unpack("<12f", data[84 + 50 * i:84 + 50 * i + 48])[3:] for i in range(n)]


def bounds(tris):
    xs, ys, zs = [t[0::3] for t in tris], [t[1::3] for t in tris], [t[2::3] for t in tris]
    flat = lambda a: [v for t in a for v in t]
    return [(round(min(flat(a)), 2), round(max(flat(a)), 2)) for a in (xs, ys, zs)]


def test_amf_plain_and_zipped_with_units(tmp_path):
    for i, data in enumerate((AMF, None)):
        src = tmp_path / f"t{i}.amf"
        if data is None:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("t.amf", AMF)
            data = buf.getvalue()
        src.write_bytes(data)
        meshconv.to_stl(src, tmp_path / f"t{i}.stl")
        tris = stl_tris((tmp_path / f"t{i}.stl").read_bytes())
        assert len(tris) == 4 and bounds(tris) == [(0, 25.4)] * 3
    bad = tmp_path / "bad.amf"
    bad.write_bytes(b"<amf><object/></amf>")
    with pytest.raises(meshconv.MeshError, match="no triangles"):
        meshconv.to_stl(bad, tmp_path / "bad.stl")


def test_step_to_watertight_mesh(tmp_path):
    src = tmp_path / "plate.step"
    src.write_bytes(STEP)
    meshconv.to_stl(src, tmp_path / "plate.stl")
    tris = stl_tris((tmp_path / "plate.stl").read_bytes())
    assert bounds(tris) == [(0, 40), (0, 30), (0, 10)]
    edges: dict = {}
    for t in tris:
        pts = [tuple(round(v, 4) for v in t[i:i + 3]) for i in (0, 3, 6)]
        for a, b in ((0, 1), (1, 2), (2, 0)):
            e = frozenset((pts[a], pts[b]))
            edges[e] = edges.get(e, 0) + 1
    assert set(edges.values()) == {2}  # closed surface: the slicer can use it
    junk = tmp_path / "junk.step"
    junk.write_bytes(b"ISO-10303-21; not really")
    with pytest.raises(meshconv.MeshError, match="STEP"):
        meshconv.to_stl(junk, tmp_path / "junk.stl")


def test_mesh_endpoint(rc):
    stl = upload(rc, b"solid cube\nendsolid cube\n", "cube.stl")
    r = rc.get(f"/api/models/{stl['id']}/mesh")
    assert r.status_code == 200 and r.content.startswith(b"solid cube")
    step = upload(rc, STEP, "plate.step")
    assert step["kind"] == "mesh"
    r = rc.get(f"/api/models/{step['id']}/mesh")
    assert r.status_code == 200 and r.headers["content-type"] == "model/stl" and "plate.stl" in r.headers["content-disposition"]
    assert bounds(stl_tris(r.content)) == [(0, 40), (0, 30), (0, 10)]
    assert rc.get(f"/api/models/{step['id']}/mesh").content == r.content  # cached
    amf = upload(rc, AMF, "tetra.amf")
    assert len(stl_tris(rc.get(f"/api/models/{amf['id']}/mesh").content)) == 4
    svg = upload(rc, b'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm"/>', "logo.svg")
    assert rc.get(f"/api/models/{svg['id']}/mesh").status_code == 422


def test_step_is_sliced_from_its_mesh(rc, tmp_path, monkeypatch):
    log = tmp_path / "orca.json"
    monkeypatch.setenv("FAKE_ORCA_LOG", str(log))
    j = slice_job(rc, data=STEP, filename="plate.step")
    assert j["status"] == "done", j.get("error")
    model_arg = json.loads(log.read_text())["argv"][-1]
    assert model_arg.endswith("plate.stl")


def test_job_model_endpoint(rc):
    j = slice_job(rc, data=STEP, filename="plate.step")
    r = rc.get(f"/api/jobs/{j['id']}/model")
    assert r.status_code == 200 and r.headers["content-type"] == "model/stl"
    assert bounds(stl_tris(r.content)) == [(0, 40), (0, 30), (0, 10)]
    j2 = slice_job(rc)
    r2 = rc.get(f"/api/jobs/{j2['id']}/model")
    assert r2.status_code == 200 and r2.content.startswith(b"solid cube")
    assert rc.get("/api/jobs/99999/model").status_code == 404


def test_thumbnails(rc, tmp_path):
    from PIL import Image
    tet = tmp_path / "tet.stl"
    meshconv.write_stl([((0, 0, 0), (20, 0, 0), (0, 20, 0)), ((0, 0, 0), (20, 0, 0), (0, 0, 20)),
                        ((20, 0, 0), (0, 20, 0), (0, 0, 20)), ((0, 20, 0), (0, 0, 0), (0, 0, 20))], tet)
    m = upload(rc, tet.read_bytes(), "tet.stl")
    r = rc.get(f"/api/models/{m['id']}/thumbnail")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    im = Image.open(io.BytesIO(r.content))
    assert im.size == (256, 256) and im.getbbox() is not None  # something was drawn
    assert rc.get(f"/api/models/{m['id']}/thumbnail", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    step = upload(rc, STEP, "plate.step")
    assert rc.get(f"/api/models/{step['id']}/thumbnail").status_code == 200
    buf = io.BytesIO()
    Image.new("RGB", (600, 300), "white").save(buf, "PNG")
    png = upload(rc, buf.getvalue(), "photo.png")
    assert Image.open(io.BytesIO(rc.get(f"/api/models/{png['id']}/thumbnail").content)).size == (256, 128)
    svg = upload(rc, b'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm"/>', "logo.svg")
    assert rc.get(f"/api/models/{svg['id']}/thumbnail").status_code == 422
    empty = upload(rc, b"solid empty\nendsolid empty\n", "empty.stl")
    assert rc.get(f"/api/models/{empty['id']}/thumbnail").status_code == 422
