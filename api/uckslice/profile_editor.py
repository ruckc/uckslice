"""Profile fragment editor backend (issue #11).

Baked-in profiles (UCKSLICE_PROFILES_DIR) are read-only. Edits are written to a user-override
directory (UCKSLICE_PROFILES_OVERRIDE_DIR, default <data_dir>/profiles) that overlays the baked-in
tree. Composition/validation reuse profiles/compose.py and profiles/validate.py unchanged by
materialising "baked-in + overrides" into a scratch directory and loading both modules from there.
"""
import hashlib
import importlib.util
import json
import re
import shutil
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

KINDS = ("base", "printers", "nozzles", "filaments", "overlays")
_SEG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_LOCK = threading.RLock()


class EditorError(Exception):
    def __init__(self, msg, status=400, details=None):
        super().__init__(msg)
        self.status, self.details = status, details or []


def _fragment_files(root: Path) -> list[str]:
    out = []
    for kind in KINDS:
        d = root / kind
        if d.is_dir():
            out += [p.relative_to(root).with_suffix("").as_posix() for p in d.rglob("*.json")]
    return sorted(out)


def _check_id(frag_id: str) -> None:
    parts = frag_id.split("/")
    if not (1 < len(parts) <= 4) or parts[0] not in KINDS or not all(_SEG.match(p) and ".." not in p for p in parts):
        raise EditorError(f"invalid fragment id {frag_id!r}", 400)


def _signature(root: Path) -> str:
    h = hashlib.sha1()
    for p in sorted(root.rglob("*")) if root.is_dir() else []:
        if p.is_file():
            st = p.stat()
            h.update(f"{p.relative_to(root)}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()


def materialize(base: Path, override: Path | None, extra: dict[str, dict] | None, dest: Path) -> None:
    """Copy base tree to dest, then overlay override fragments, then in-memory `extra` fragments."""
    for item in ("compose.py", "validate.py", "known_keys.txt"):
        if (base / item).exists():
            shutil.copy2(base / item, dest / item)
    for kind in KINDS:
        if (base / kind).is_dir():
            shutil.copytree(base / kind, dest / kind, dirs_exist_ok=True)
        if override and (override / kind).is_dir():
            shutil.copytree(override / kind, dest / kind, dirs_exist_ok=True)
    for fid, content in (extra or {}).items():
        p = dest / f"{fid}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(content))


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@contextmanager
def tooling(root: Path):
    """Yield (compose, validate) modules loaded from `root` (validate imports `compose` by name)."""
    with _LOCK:
        saved = sys.modules.get("compose")
        try:
            comp = _load_module("compose", root / "compose.py")
            sys.modules["compose"] = comp
            val = _load_module("uckslice_validate", root / "validate.py")
            yield comp, val
        finally:
            if saved is None:
                sys.modules.pop("compose", None)
            else:
                sys.modules["compose"] = saved


class ProfileEditor:
    def __init__(self, base: Path, override: Path):
        self.base, self.override = Path(base), Path(override)

    # --- ids / io -------------------------------------------------------------------------
    def ids(self) -> list[str]:
        """Baked-in fragments plus materials (filaments) created here, which exist only in the override tree."""
        return sorted(set(_fragment_files(self.base)) | set(self.custom_ids()))

    def custom_ids(self) -> list[str]:
        return [i for i in _fragment_files(self.override) if i.startswith("filaments/")
                and not (self.base / f"{i}.json").exists()]

    def _known(self, frag_id: str, create: bool = False) -> str:
        _check_id(frag_id)
        if frag_id not in self.ids() and not (create and frag_id.count("/") == 1 and frag_id.startswith("filaments/")):
            raise EditorError(f"unknown fragment {frag_id!r}", 404)
        return frag_id

    def _read(self, path: Path) -> dict:
        return json.loads(path.read_text())

    def list(self) -> list[dict]:
        custom = set(self.custom_ids())
        return [{"id": i, "kind": i.split("/")[0], "custom": i in custom,
                 "modified": i not in custom and (self.override / f"{i}.json").exists()} for i in self.ids()]

    def get(self, frag_id: str) -> dict:
        self._known(frag_id)
        op = self.override / f"{frag_id}.json"
        base = self.base / f"{frag_id}.json"
        if not base.exists():  # a material created here: no baked-in default, deleting it removes it
            content = self._read(op)
            return {"id": frag_id, "content": content, "default": None, "modified": False, "custom": True}
        default = self._read(base)
        modified = op.exists()
        return {"id": frag_id, "content": self._read(op) if modified else default, "default": default,
                "modified": modified, "custom": False}

    # --- validation -----------------------------------------------------------------------
    def _validate(self, extra: dict[str, dict], combo: tuple | None = None) -> dict:
        """Compose/validate with `extra` fragments overlaid. combo=None validates every combination."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            materialize(self.base, self.override, extra, root)
            with tooling(root) as (comp, val):
                for fid, content in (extra or {}).items():
                    val.check_fragment(f"{fid}.json", content)
                composed = None
                try:
                    if combo:
                        p, n, f, b = combo
                        for what, v, allowed in (("printer", p, comp.PRINTERS), ("nozzle", n, comp.NOZZLES), ("filament", f, comp.FILAMENTS)):
                            if v not in allowed:
                                raise EditorError(f"unknown {what} {v!r}", 404)
                        composed = comp.compose(p, n, f, b)
                        val.check_combo(p, n, f, b)
                    else:
                        for c in comp.combos():
                            try:
                                val.check_combo(*c)
                            except KeyError as e:
                                val.err(f"{'/'.join(map(str, c))}: missing required key {e}")
                except KeyError as e:
                    val.err(f"composition failed: missing required key {e}")
                return {"errors": list(val.errors), "warnings": sorted(set(val.warnings)), "composed": composed}

    def validate_compose(self, printer: str, nozzle: str, filament: str, brick: bool, drafts: dict | None = None) -> dict:
        extra = {}
        for fid, content in (drafts or {}).items():
            self._known(fid)
            self._require_object(content)
            extra[fid] = content
        r = self._validate(extra, (printer, nozzle, filament, bool(brick)))
        c = r["composed"]
        out = {"errors": r["errors"], "warnings": r["warnings"], "ok": not r["errors"]}
        if c:
            meta = c["meta"]
            out.update(machine=c["machine"], process=c["process"], filament=c["filament"], meta=meta,
                       status={"machine": meta["machine"].get("_status"), "process": meta["process"].get("_status"),
                               "filament": meta["filament"].get("_status")})
        return out

    @staticmethod
    def _require_object(content) -> None:
        if not isinstance(content, dict):
            raise EditorError("fragment must be a JSON object", 422)

    # --- writes ---------------------------------------------------------------------------
    def put(self, frag_id: str, content) -> dict:
        """Save an edit, or create a new material (a new filaments/<id>)."""
        self._known(frag_id, create=True)
        self._require_object(content)
        if frag_id not in self.ids() and content.get("type") != "filament":
            raise EditorError("a new material must be a filament fragment (\"type\": \"filament\")", 422)
        r = self._validate({frag_id: content})
        if r["errors"]:
            raise EditorError("validation failed", 422, r["errors"])
        dest = self.override / f"{frag_id}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        tmp.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(dest)
        return {**self.get(frag_id), "warnings": r["warnings"]}

    def revert(self, frag_id: str) -> dict:
        """Undo edits to a baked-in fragment, or delete a material created here."""
        self._known(frag_id)
        custom = frag_id in self.custom_ids()
        (self.override / f"{frag_id}.json").unlink(missing_ok=True)
        return {"id": frag_id, "deleted": True} if custom else self.get(frag_id)
