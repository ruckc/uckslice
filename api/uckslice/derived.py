"""Derived profiles (issue #23): named user profiles that reference a parent and store only a delta of overrides.

A derived profile is `{id, name, description, printer, nozzle, filament, brick_layers, parent, overrides, ...}`:
  * printer/nozzle/filament pin the base combination; each may be null ("any"), in which case it is chosen at job time
  * parent is another derived profile id (or null = the baked-in layered profile for the combination)
  * overrides is the delta (catalog key -> Orca-form value), validated against the catalog and profiles/validate.py
Stored as <override dir>/derived/<id>.json (default data_dir/profiles/derived); baked-in profiles are never modified.
Chains are allowed up to MAX_DEPTH profiles (self + ancestors) and cycles are rejected.
"""
from __future__ import annotations  # method named `list` shadows the builtin in annotations (py3.12)

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .profiles import ProfileError
from .settings_api import (OverrideError, apply_to_profile, catalog_of, http_error, normalize, validate_for)

MAX_DEPTH = 3
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
COMBO = ("printer", "nozzle", "filament")


class DerivedError(Exception):
    def __init__(self, msg, status=400, errors=None):
        super().__init__(msg)
        self.status, self.errors = status, errors or [msg]


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48]
    return s or "profile"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DerivedStore:
    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.lock = threading.RLock()

    def _path(self, pid: str) -> Path:
        if not _ID.match(pid or ""):
            raise DerivedError(f"invalid derived profile id {pid!r}", 404)
        return self.dir / f"{pid}.json"

    def get(self, pid: str) -> dict:
        p = self._path(pid)
        if not p.is_file():
            raise DerivedError(f"unknown derived profile {pid!r}", 404)
        return json.loads(p.read_text(encoding="utf-8"))

    def exists(self, pid: str) -> bool:
        return bool(pid) and bool(_ID.match(pid)) and self._path(pid).is_file()

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []:
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return out

    def write(self, doc: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self._path(doc["id"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(p)

    def delete(self, pid: str) -> None:
        self._path(pid).unlink(missing_ok=True)

    def children(self, pid: str) -> list[str]:
        return [d["id"] for d in self.list() if d.get("parent") == pid]

    def unique_id(self, name: str) -> str:
        base, n, cand = slug(name), 1, slug(name)
        while self._path(cand).exists():
            n += 1
            cand = f"{base}-{n}"
        return cand

    def chain(self, pid: str, *, start: dict | None = None) -> list[dict]:
        """Docs from the root ancestor to `pid` (inclusive). `start` substitutes an unsaved version of pid.
        Raises DerivedError on cycles or depth > MAX_DEPTH."""
        out, seen, cur = [], set(), pid
        doc = start
        while cur:
            if cur in seen:
                raise DerivedError(f"cycle in derived profile parents at {cur!r}", 409)
            seen.add(cur)
            d = doc if (doc is not None and doc["id"] == cur) else self.get(cur)
            out.append(d)
            cur = d.get("parent")
        if len(out) > MAX_DEPTH:
            raise DerivedError(f"derived profile chain is {len(out)} deep; the maximum is {MAX_DEPTH}", 422)
        return out[::-1]


def get_store(request: Request) -> DerivedStore:
    st = request.app.state
    if not hasattr(st, "derived"):
        base = st.s.profiles_override_dir or (st.s.data_dir / "profiles")
        st.derived = DerivedStore(Path(base) / "derived")
    return st.derived


def effective_combo(chain: list[dict]) -> dict:
    """Merged printer/nozzle/filament across the chain; conflicts raise DerivedError(422)."""
    out = {k: None for k in COMBO}
    for d in chain:
        for k in COMBO:
            v = d.get(k)
            if v is None:
                continue
            if out[k] is not None and out[k] != v:
                raise DerivedError(f"{d['id']}: {k} {v!r} conflicts with parent's {out[k]!r}", 422)
            out[k] = v
    return out


def chain_overrides(store: DerivedStore, pid: str, doc: dict | None = None):
    """-> (chain ids root..leaf, merged normalised overrides, brick flag). Raises HTTPException when unusable."""
    try:
        chain = store.chain(pid, start=doc)
    except DerivedError as e:
        raise HTTPException(e.status, {"message": str(e), "errors": e.errors})
    merged, brick = {}, False
    for d in chain:
        merged.update(d.get("overrides") or {})
        brick = brick or bool(d.get("brick_layers"))
    return [d["id"] for d in chain], merged, brick


# --- schema + routes ------------------------------------------------------------------------------
class DerivedCreate(BaseModel):
    name: str
    description: str = ""
    printer: str | None = None
    nozzle: str | None = None
    filament: str | None = None
    brick_layers: bool = False
    parent: str | None = None
    overrides: dict = {}


class DerivedUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    printer: str | None = None
    nozzle: str | None = None
    filament: str | None = None
    brick_layers: bool | None = None
    parent: str | None = None
    overrides: dict | None = None
    clear_parent: bool = False  # parent=null is "unchanged"; use this to detach


class CloneBody(BaseModel):
    name: str


router = APIRouter(prefix="/api/derived-profiles", tags=["derived-profiles"])


def _err(e: Exception) -> HTTPException:
    if isinstance(e, OverrideError):
        return http_error(e)
    return HTTPException(e.status, {"message": str(e), "errors": e.errors})


def _check_names(doc: dict, st) -> None:
    lst = st.profiles.listing()
    for k, key in (("printer", "printers"), ("nozzle", "nozzles"), ("filament", "filaments")):
        if doc.get(k) is not None and str(doc[k]) not in lst[key]:
            raise DerivedError(f"unknown {k} {doc[k]!r}", 422)
        if doc.get(k) is not None:
            doc[k] = str(doc[k])
    if not doc["name"].strip():
        raise DerivedError("name must not be empty", 422)


def _validate_doc(request: Request, doc: dict) -> list[str]:
    """Catalog + validate.py rules for `doc` with its parent chain; returns warnings. Raises DerivedError/OverrideError."""
    st, store, cat = request.app.state, get_store(request), catalog_of(request)
    _check_names(doc, st)
    chain = store.chain(doc["id"], start=doc)
    combo = effective_combo(chain)
    merged, brick = {}, False
    for d in chain:
        merged.update(d.get("overrides") or {})
        brick = brick or bool(d.get("brick_layers"))
    c = tuple(combo[k] for k in COMBO)
    return validate_for(st, cat, merged, c if all(c) else None, brick)


def _view(store: DerivedStore, d: dict) -> dict:
    chain = store.chain(d["id"])
    return {**d, "depth": len(chain), "chain": [x["id"] for x in chain], "children": store.children(d["id"]),
            "effective_combo": effective_combo(chain)}


@router.get("")
def list_derived(request: Request):
    store = get_store(request)
    out = []
    for d in store.list():
        try:
            out.append(_view(store, d))
        except DerivedError:
            out.append({**d, "depth": None, "chain": [], "children": store.children(d["id"]), "effective_combo": {}})
    return out


@router.post("", status_code=201)
def create_derived(body: DerivedCreate, request: Request):
    store, cat = get_store(request), catalog_of(request)
    try:
        with store.lock:
            if body.parent and not store.exists(body.parent):
                raise DerivedError(f"unknown parent {body.parent!r}", 422)
            doc = {"id": store.unique_id(body.name), "name": body.name.strip(), "description": body.description,
                   "printer": body.printer, "nozzle": body.nozzle, "filament": body.filament,
                   "brick_layers": body.brick_layers, "parent": body.parent,
                   "overrides": normalize(cat, body.overrides), "created_at": _now(), "updated_at": _now()}
            warnings = _validate_doc(request, doc)
            store.write(doc)
            return {**_view(store, doc), "warnings": warnings}
    except (DerivedError, OverrideError) as e:
        raise _err(e)


@router.get("/{pid}")
def get_derived(pid: str, request: Request):
    store = get_store(request)
    try:
        return _view(store, store.get(pid))
    except DerivedError as e:
        raise _err(e)


@router.put("/{pid}")
def update_derived(pid: str, body: DerivedUpdate, request: Request):
    """Rename / edit / re-base. Changing `parent` re-bases the delta onto another profile (validated again)."""
    store, cat = get_store(request), catalog_of(request)
    try:
        with store.lock:
            doc = store.get(pid)
            new = dict(doc)
            fields = body.model_fields_set
            for k in ("name", "description", "printer", "nozzle", "filament", "brick_layers"):
                if k in fields and getattr(body, k) is not None:
                    new[k] = getattr(body, k)
            for k in COMBO:  # explicit null detaches the combination pin
                if k in fields and getattr(body, k) is None:
                    new[k] = None
            if body.clear_parent:
                new["parent"] = None
            elif "parent" in fields and body.parent is not None:
                if body.parent == pid:
                    raise DerivedError("a profile cannot be its own parent", 409)
                if not store.exists(body.parent):
                    raise DerivedError(f"unknown parent {body.parent!r}", 422)
                new["parent"] = body.parent
            if body.overrides is not None:
                new["overrides"] = normalize(cat, body.overrides)
            new["updated_at"] = _now()
            warnings = _validate_doc(request, new)
            _check_descendants(request, new)
            store.write(new)
            return {**_view(store, new), "warnings": warnings}
    except (DerivedError, OverrideError) as e:
        raise _err(e)


def _check_descendants(request: Request, new: dict) -> None:
    """Descendants resolve through the unsaved `new`; the edit must keep their depth, combo and rules valid."""
    store = get_store(request)

    def walk(doc: dict) -> None:
        for cid in store.children(doc["id"]):
            child = store.get(cid)
            seen, full = {cid}, [child, doc]  # leaf .. root
            cur = doc.get("parent")
            while cur:
                if cur in seen or cur == cid:
                    raise DerivedError(f"cycle in derived profile parents at {cur!r}", 409)
                seen.add(cur)
                d = new if cur == new["id"] else store.get(cur)
                full.append(d)
                cur = d.get("parent")
            if len(full) > MAX_DEPTH:
                raise DerivedError(f"{cid}: chain would be {len(full)} deep; the maximum is {MAX_DEPTH}", 422)
            combo = effective_combo(full[::-1])
            merged, brick = {}, False
            for d in full[::-1]:
                merged.update(d.get("overrides") or {})
                brick = brick or bool(d.get("brick_layers"))
            c = tuple(combo[k] for k in COMBO)
            try:
                validate_for(request.app.state, catalog_of(request), merged, c if all(c) else None, brick)
            except OverrideError as e:
                raise DerivedError(f"descendant {cid} would become invalid", 422, e.errors)
            walk(child)

    walk(new)


@router.delete("/{pid}", status_code=204)
def delete_derived(pid: str, request: Request):
    store = get_store(request)
    try:
        store.get(pid)
        kids = store.children(pid)
        if kids:
            raise DerivedError(f"{pid} is the parent of {', '.join(kids)}; delete or re-base those first", 409)
        store.delete(pid)
    except DerivedError as e:
        raise _err(e)


@router.post("/{pid}/clone", status_code=201)
def clone_derived(pid: str, body: CloneBody, request: Request):
    store = get_store(request)
    try:
        with store.lock:
            src = store.get(pid)
            doc = {**src, "id": store.unique_id(body.name), "name": body.name.strip(),
                   "created_at": _now(), "updated_at": _now()}
            warnings = _validate_doc(request, doc)
            store.write(doc)
            return {**_view(store, doc), "warnings": warnings}
    except (DerivedError, OverrideError) as e:
        raise _err(e)


def _representative(request: Request, combo: dict) -> tuple[str, str, str]:
    from .settings_api import representative_combos
    base = representative_combos(request.app.state)[0]
    return tuple(combo.get(k) or base[i] for i, k in enumerate(COMBO))


@router.get("/{pid}/diff")
def diff_derived(pid: str, request: Request):
    """This profile's own delta against its parent (parent derived chain, or the baked-in base for the combination)."""
    from .settings_api import split_by_scope  # noqa: F401  (kept for symmetry with resolve)
    st, store, cat = request.app.state, get_store(request), catalog_of(request)
    try:
        doc = store.get(pid)
        chain = store.chain(pid)
        combo = effective_combo(chain)
    except DerivedError as e:
        raise _err(e)
    printer, nozzle, filament = _representative(request, combo)
    try:
        prof = st.profiles.resolve(printer, nozzle, filament, any(bool(d.get("brick_layers")) for d in chain[:-1]))
    except ProfileError as e:
        raise HTTPException(422, str(e))
    parent_ov = {}
    for d in chain[:-1]:
        parent_ov.update(d.get("overrides") or {})
    parent = apply_to_profile(cat, prof, parent_ov)
    rows = []
    for k, v in sorted((doc.get("overrides") or {}).items()):
        e = cat["settings"].get(k, {})
        before = getattr(parent, e.get("scope", "process"), {}).get(k)
        rows.append({"key": k, "label": e.get("label", k), "category": e.get("category"), "group": e.get("group"),
                     "scope": e.get("scope"), "from": before, "to": v, "changed": before != v})
    return {"id": pid, "parent": doc.get("parent"),
            "against": {"printer": printer, "nozzle": nozzle, "filament": filament}, "diff": rows}


@router.get("/{pid}/resolve")
def resolve_derived(pid: str, request: Request, printer: str | None = None, nozzle: str | None = None,
                    filament: str | None = None, brick: bool = False):
    """Flatten the chain: merged overrides plus the composed profile (machine/process/filament) they produce."""
    st, store, cat = request.app.state, get_store(request), catalog_of(request)
    try:
        chain = store.chain(pid)
        combo = effective_combo(chain)
    except DerivedError as e:
        raise _err(e)
    want = {"printer": printer, "nozzle": nozzle, "filament": filament}
    for k in COMBO:
        if combo[k] and want[k] and combo[k] != want[k]:
            raise HTTPException(422, {"message": f"{k} {want[k]!r} does not match the profile's {combo[k]!r}",
                                      "errors": [f"{k} mismatch"]})
        combo[k] = combo[k] or want[k]
    if not all(combo.values()):
        raise HTTPException(422, {"message": "printer, nozzle and filament are required (profile does not pin them)",
                                  "errors": ["printer, nozzle and filament are required"]})
    merged, eff_brick = {}, brick
    for d in chain:
        merged.update(d.get("overrides") or {})
        eff_brick = eff_brick or bool(d.get("brick_layers"))
    try:
        prof = st.profiles.resolve(combo["printer"], combo["nozzle"], combo["filament"], eff_brick)
    except ProfileError as e:
        raise HTTPException(422, str(e))
    errors, warnings = [], []
    try:
        warnings = validate_for(st, cat, merged, (combo["printer"], combo["nozzle"], combo["filament"]), eff_brick)
    except OverrideError as e:
        errors = e.errors
    out = apply_to_profile(cat, prof, merged)
    return {"id": pid, "chain": [d["id"] for d in chain], "combo": combo, "brick_layers": eff_brick,
            "overrides": merged, "ok": not errors, "errors": errors, "warnings": warnings,
            "machine": out.machine, "process": out.process, "filament": out.filament}
