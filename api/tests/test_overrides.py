"""Settings catalog, per-job overrides (#22) and derived profiles (#23)."""
import json
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from uckslice.main import create_app
from uckslice.settings_api import OverrideError, load_catalog, normalize

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
EXTENSION_KEYS = {"staggered_perimeters"}  # brick layers (Orca PR #8181), same allowance as validate.py


@pytest.fixture(scope="module")
def cat():
    return load_catalog(PROFILES)


@pytest.fixture
def rc(settings, tmp_path):
    s = replace(settings, profiles_dir=PROFILES, profiles_override_dir=tmp_path / "ovr")
    with TestClient(create_app(s)) as c:
        c.ovr = tmp_path / "ovr"
        yield c


def wait_done(c, jid):
    for _ in range(200):
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("timeout")


def post_job(c, **data):
    d = {"printer": "ender5", "nozzle": "0.4", "filament": "pla", **data}
    return c.post("/api/jobs", files={"model": ("cube.stl", b"solid")}, data=d)


# --- catalog ----------------------------------------------------------------------------------
def test_catalog_keys_exist_in_known_keys(cat):
    known = {l.strip() for l in (PROFILES / "known_keys.txt").read_text().splitlines() if l.strip() and not l.startswith("#")}
    missing = [k for k in cat["settings"] if k not in known and k not in EXTENSION_KEYS]
    assert not missing, missing
    assert all(k == v["key"] for k, v in cat["settings"].items())


def test_catalog_content(cat):
    s = cat["settings"]
    assert len(s) > 400
    st = s["support_type"]
    assert st["type"] == "enum" and st["scope"] == "process" and st["category"] == "Support"
    assert "tree(auto)" in [o["value"] for o in st["enum"]]
    assert s["layer_height"]["unit"] == "mm" and s["layer_height"]["min"] == 0
    assert s["wall_loops"]["type"] == "int" and s["wall_loops"]["max"] == 1000
    assert s["nozzle_temperature"]["scope"] == "filament" and s["nozzle_temperature"]["vector"]
    assert s["retraction_length"]["scope"] == "machine"
    assert {e["level"] for e in s.values()} == {"basic", "advanced", "expert"}
    assert {e["type"] for e in s.values()} <= {"bool", "int", "float", "percent", "string", "enum", "list"}
    assert cat["source"]["sha"] == "f3b0c40d703c2ba2f8df77c0e3df41c2b1eeaebd"


# --- normalisation ------------------------------------------------------------------------------
def test_normalize(cat):
    n = normalize(cat, {"wall_loops": 4, "support_type": "tree(auto)", "enable_support": True,
                        "sparse_infill_density": 30, "nozzle_temperature": 215, "layer_height": 0.16})
    assert n == {"wall_loops": "4", "support_type": "tree(auto)", "enable_support": "1",
                 "sparse_infill_density": "30%", "nozzle_temperature": ["215"], "layer_height": "0.16"}


@pytest.mark.parametrize("bad", [{"nope_key": 1}, {"wall_loops": 2.5}, {"wall_loops": -1}, {"support_type": "wavy"},
                                 {"enable_support": "maybe"}, {"layer_height": "abc"}, "x"])
def test_normalize_rejects(cat, bad):
    with pytest.raises(OverrideError):
        normalize(cat, bad)


# --- API: catalog / validate / baseline ------------------------------------------------------------
def test_catalog_endpoint_and_baseline(rc):
    assert rc.get("/api/settings/catalog").json()["settings"]["wall_loops"]["label"] == "Wall loops"
    b = rc.get("/api/settings/baseline", params={"printer": "ender5", "nozzle": "0.4", "filament": "pla"}).json()["values"]
    assert b["layer_height"] == "0.2" and b["nozzle_temperature"] == ["210"]


def test_validate_endpoint(rc):
    q = {"printer": "ender5", "nozzle": "0.4", "filament": "pla"}
    assert rc.post("/api/settings/validate", json={**q, "overrides": {"wall_loops": 5}}).json()["ok"]
    r = rc.post("/api/settings/validate", json={**q, "overrides": {"layer_height": 0.4}}).json()  # > 80% of the nozzle
    assert not r["ok"] and any("80%" in e for e in r["errors"])
    r = rc.post("/api/settings/validate", json={**q, "overrides": {"bogus": 1}}).json()
    assert not r["ok"] and "unknown setting" in r["errors"][0]


# --- jobs ---------------------------------------------------------------------------------------
def test_job_overrides_applied_and_recorded(rc, monkeypatch, tmp_path):
    log = tmp_path / "orca.json"
    monkeypatch.setenv("FAKE_ORCA_LOG", str(log))
    r = post_job(rc, overrides=json.dumps({"wall_loops": 6, "nozzle_temperature": [218]}))
    assert r.status_code == 202, r.text
    assert r.json()["overrides"] == {"wall_loops": "6", "nozzle_temperature": ["218"]}
    assert wait_done(rc, r.json()["id"])["status"] == "done"
    loaded = json.loads(log.read_text())["loaded"]
    proc = next(d for d in loaded if d.get("type") == "process")
    fil = next(d for d in loaded if d.get("type") == "filament")
    assert proc["wall_loops"] == "6" and fil["nozzle_temperature"] == ["218"]
    assert proc["layer_height"] == "0.2"  # untouched layers survive


@pytest.mark.parametrize("ov", [{"bogus_key": 1}, {"layer_height": 0.4}, {"wall_loops": "x"}])
def test_job_rejects_bad_overrides(rc, ov):
    r = post_job(rc, overrides=json.dumps(ov))
    assert r.status_code == 422 and r.json()["detail"]["errors"]
    assert rc.get("/api/jobs").json() == []  # nothing recorded
    assert post_job(rc, overrides="{not json").status_code == 422


def test_job_without_overrides_unchanged(rc):
    r = post_job(rc)
    assert r.status_code == 202 and r.json()["overrides"] == {} and r.json()["derived_profile"] is None


# --- derived profiles -----------------------------------------------------------------------------
TREE = {"enable_support": 1, "support_type": "tree(auto)"}


def mk(rc, name, **kw):
    r = rc.post("/api/derived-profiles", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_derived_crud_and_files(rc):
    d = mk(rc, "Tree support", overrides=TREE, printer="ender5")
    assert d["id"] == "tree-support" and d["overrides"] == {"enable_support": "1", "support_type": "tree(auto)"}
    f = rc.ovr / "derived" / "tree-support.json"
    assert f.is_file() and json.loads(f.read_text())["printer"] == "ender5"
    assert mk(rc, "Tree support")["id"] == "tree-support-2"
    assert {x["id"] for x in rc.get("/api/derived-profiles").json()} == {"tree-support", "tree-support-2"}
    r = rc.put("/api/derived-profiles/tree-support", json={"name": "Trees", "overrides": {**TREE, "wall_loops": 3}})
    assert r.json()["name"] == "Trees" and r.json()["overrides"]["wall_loops"] == "3"
    c = rc.post("/api/derived-profiles/tree-support/clone", json={"name": "Trees copy"}).json()
    assert c["id"] == "trees-copy" and c["overrides"] == r.json()["overrides"]
    assert rc.delete("/api/derived-profiles/trees-copy").status_code == 204
    assert rc.get("/api/derived-profiles/trees-copy").status_code == 404
    # baked-in profiles were never touched
    assert not list((rc.ovr).glob("nozzles")) and not list(rc.ovr.glob("base"))


def test_derived_validation(rc):
    assert rc.post("/api/derived-profiles", json={"name": "x", "overrides": {"bogus": 1}}).status_code == 422
    r = rc.post("/api/derived-profiles", json={"name": "x", "printer": "ender5", "nozzle": "0.4", "overrides": {"layer_height": 0.4}})
    assert r.status_code == 422 and any("80%" in e for e in r.json()["detail"]["errors"])
    assert rc.post("/api/derived-profiles", json={"name": "x", "printer": "nope"}).status_code == 422
    assert rc.post("/api/derived-profiles", json={"name": "x", "parent": "ghost"}).status_code == 422
    assert rc.get("/api/derived-profiles").json() == []


def test_chain_depth_and_cycle(rc):
    a = mk(rc, "a", overrides={"wall_loops": 3})
    b = mk(rc, "b", parent=a["id"], overrides={"wall_loops": 4, "sparse_infill_density": 25})
    c = mk(rc, "c", parent=b["id"], overrides=TREE)
    assert c["depth"] == 3 and c["chain"] == ["a", "b", "c"]
    r = rc.post("/api/derived-profiles", json={"name": "d", "parent": "c"})
    assert r.status_code == 422 and "deep" in r.json()["detail"]["message"]
    # cycle: a -> parent c would loop
    r = rc.put("/api/derived-profiles/a", json={"parent": "c"})
    assert r.status_code == 409
    assert rc.put("/api/derived-profiles/a", json={"parent": "a"}).status_code == 409
    # re-basing under a deep chain exceeds the depth limit (for the profile itself or its descendants)
    mk(rc, "x"); y = mk(rc, "y", parent="x")
    assert rc.put("/api/derived-profiles/x", json={"parent": "c"}).status_code == 422
    assert rc.put("/api/derived-profiles/a", json={"parent": "y"}).status_code == 422
    assert rc.get("/api/derived-profiles/a").json()["parent"] is None  # failed edits are not saved
    # deleting a parent with children is refused
    assert rc.delete("/api/derived-profiles/a").status_code == 409
    # resolve merges root -> leaf
    res = rc.get("/api/derived-profiles/c/resolve", params={"printer": "ender5", "nozzle": "0.4", "filament": "pla"}).json()
    assert res["overrides"]["wall_loops"] == "4" and res["process"]["support_type"] == "tree(auto)" and res["ok"]
    assert res["process"]["sparse_infill_density"] == "25%"
    assert y["depth"] == 2


def test_diff(rc):
    mk(rc, "base-strong", overrides={"wall_loops": 4})
    mk(rc, "child", parent="base-strong", overrides={"wall_loops": 5, "top_shell_layers": 6})
    d = rc.get("/api/derived-profiles/child/diff").json()
    rows = {r["key"]: r for r in d["diff"]}
    assert rows["wall_loops"]["from"] == "4" and rows["wall_loops"]["to"] == "5"
    assert rows["top_shell_layers"]["from"] is not None and rows["top_shell_layers"]["to"] == "6"
    root = rc.get("/api/derived-profiles/base-strong/diff").json()["diff"][0]
    assert root["from"] == "3" and root["to"] == "4"  # vs the baked-in ender5 base


def test_job_with_derived_profile(rc, monkeypatch, tmp_path):
    log = tmp_path / "o.json"
    monkeypatch.setenv("FAKE_ORCA_LOG", str(log))
    mk(rc, "tree", overrides=TREE, printer="ender5")
    mk(rc, "strong", parent="tree", overrides={"wall_loops": 5}, brick_layers=True)
    r = post_job(rc, derived_profile="strong", overrides=json.dumps({"wall_loops": 6}))
    assert r.status_code == 202, r.text
    j = r.json()
    assert j["derived_profile"] == "strong" and j["brick_layers"] is True
    assert j["overrides"] == {"wall_loops": "6"}
    assert j["effective_overrides"] == {"enable_support": "1", "support_type": "tree(auto)", "wall_loops": "6"}
    assert wait_done(rc, j["id"])["status"] == "done"
    proc = next(d for d in json.loads(log.read_text())["loaded"] if d.get("type") == "process")
    assert proc["support_type"] == "tree(auto)" and proc["wall_loops"] == "6" and proc["staggered_perimeters"] == "1"
    # later edits to the profile do not change the recorded job
    rc.put("/api/derived-profiles/strong", json={"overrides": {"wall_loops": 2}})
    assert rc.get(f"/api/jobs/{j['id']}").json()["effective_overrides"]["wall_loops"] == "6"
    assert post_job(rc, derived_profile="ghost").status_code == 422
    assert post_job(rc, printer="a350", derived_profile="tree").status_code == 422  # pinned to ender5


@pytest.mark.parametrize("name", ["tree-support", "strong"])
def test_documented_templates_are_valid(rc, name):
    body = json.loads((PROFILES / "derived_templates" / f"{name}.json").read_text())
    r = rc.post("/api/derived-profiles", json=body)  # not pinned to a combination: validated on every printer
    assert r.status_code == 201, r.text
    assert r.json()["id"] == name
    for printer in ("ender5", "a350"):
        res = rc.get(f"/api/derived-profiles/{name}/resolve", params={"printer": printer, "nozzle": "0.4", "filament": "pla"}).json()
        assert res["ok"], res["errors"]
    if name == "tree-support":
        assert res["process"]["support_type"] == "tree(auto)" and res["process"]["enable_support"] == "1"
    else:
        assert res["process"]["wall_loops"] == "4" and res["process"]["staggered_perimeters"] == "1"
