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
import json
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
    def __init__(self, root: Path):
        self.root = Path(root)

    def _ids(self, kind: str) -> list[str]:
        d = self.root / kind
        return sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []

    def listing(self) -> dict:
        return {
            "printers": self._ids("printer"),
            "nozzles": sorted({i.split("__")[-1] for i in self._ids("nozzle")}),
            "filaments": self._ids("filament"),
        }

    def resolve(self, printer: str, nozzle: str, filament: str) -> ResolvedProfile:
        printer, nozzle, filament = _safe(printer), _safe(nozzle), _safe(filament)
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
        return ResolvedProfile(machine, process, fil, printer, nozzle, filament)
