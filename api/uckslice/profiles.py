"""Profile loader/merge contract (issue #3).

Layout under profiles/:
  printer/<printer_id>.json    machine settings (layer 1)
  nozzle/<nozzle>.json         e.g. nozzle/0.4.json, merged over printer (layer 2)
  nozzle/<printer_id>__<nozzle>.json  optional printer-specific nozzle layer (wins over generic)
  process/<printer_id>.json    optional process (print) settings; process/default.json fallback
  filament/<filament_id>.json  filament settings

Merge: shallow-key override where later layers win; nested dicts are deep-merged.
Resolved result: machine = printer + nozzle, process, filament -> three dicts that the
engine adapter writes out and passes to the slicer.
"""
import importlib.util
import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


class ProfileError(Exception):
    pass


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class ResolvedProfile:
    machine: dict
    process: dict
    filament: dict
    printer: str = ""
    nozzle: str = ""
    filament_id: str = ""


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        raise ProfileError(f"missing profile file {path}")
    except json.JSONDecodeError as e:
        raise ProfileError(f"invalid JSON in {path}: {e}")


def _safe(name: str) -> str:
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise ProfileError(f"invalid profile id {name!r}")
    return name


class ProfileStore:
    def __init__(self, root: Path, override: Path | None = None):
        self.root = Path(root)
        self.override = Path(override) if override else None
        self._mat = None  # (signature, TemporaryDirectory) of baked-in + override overlay

    def _composer(self):
        """Use profiles/compose.py (the real layered profile set) when present."""
        root = self.root
        if self.override and (self.root / "compose.py").exists() and any(self.override.rglob("*.json")):
            from .profile_editor import _signature, materialize
            sig = _signature(self.override)
            if not self._mat or self._mat[0] != sig:
                td = tempfile.TemporaryDirectory()
                materialize(self.root, self.override, None, Path(td.name))
                self._mat = (sig, td)
            root = Path(self._mat[1].name)
        path = root / "compose.py"
        if not path.exists():
            return None
        spec = importlib.util.spec_from_file_location("uckslice_compose", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _ids(self, kind: str) -> list[str]:
        d = self.root / kind
        return sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []

    def listing(self) -> dict:
        c = self._composer()
        if c:
            info = []
            for f in c.FILAMENTS:  # display names and notes for the pickers (meta keys of the fragment)
                d = c.load("filaments", f"{f}.json") or {}
                info.append({"id": f, "label": d.get("_label") or f.upper(), "notes": d.get("_notes"),
                             "abrasive": bool(d.get("_abrasive"))})
            return {"printers": list(c.PRINTERS), "nozzles": list(c.NOZZLES), "filaments": list(c.FILAMENTS),
                    "filament_info": info}
        return {
            "printers": self._ids("printer"),
            "nozzles": sorted({i.split("__")[-1] for i in self._ids("nozzle")}),
            "filaments": self._ids("filament"),
        }

    def resolve(self, printer: str, nozzle: str, filament: str, brick: bool = False) -> ResolvedProfile:
        printer, nozzle, filament = _safe(printer), _safe(nozzle), _safe(filament)
        c = self._composer()
        if c:
            if printer not in c.PRINTERS or nozzle not in c.NOZZLES or filament not in c.FILAMENTS:
                raise ProfileError(f"unknown profile combination {printer}/{nozzle}/{filament}")
            r = c.compose(printer, nozzle, filament, brick)
            return ResolvedProfile(r["machine"], r["process"], r["filament"], printer, nozzle, filament)
        r = self.root
        machine = _load(r / "printer" / f"{printer}.json")
        generic = r / "nozzle" / f"{nozzle}.json"
        specific = r / "nozzle" / f"{printer}__{nozzle}.json"
        if generic.exists():
            machine = deep_merge(machine, _load(generic))
        if specific.exists():
            machine = deep_merge(machine, _load(specific))
        if not generic.exists() and not specific.exists():
            raise ProfileError(f"no nozzle profile for {nozzle}")
        proc_path = r / "process" / f"{printer}.json"
        if not proc_path.exists():
            proc_path = r / "process" / "default.json"
        process = _load(proc_path) if proc_path.exists() else {}
        fil = _load(r / "filament" / f"{filament}.json")
        if brick:
            process = {**process, "staggered_perimeters": "1"}
        return ResolvedProfile(machine, process, fil, printer, nozzle, filament)
