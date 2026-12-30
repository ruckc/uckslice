#!/usr/bin/env python3
"""Compose layered uckslice profile fragments into flat OrcaSlicer profiles.

Layer order (later wins):
  machine : base/machine < printers/<p>/machine < nozzles/<n>/machine
  process : base/process (brick layers on) < printers/<p>/process < nozzles/<n>/process [< overlays/no_brick_layers when off] < filaments/<f>._process
  filament: base/filament < filaments/<f> < printers/<p>/filaments/<f> (optional)

Keys starting with "_" are repo-only metadata; they are stripped from output
(and returned separately so validate.py can use them).

Usage:
  compose.py --printer ender5 --nozzle 0.4 --filament pla [--brick] --out DIR
  compose.py --all --out DIR
"""
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PRINTERS = sorted(os.listdir(os.path.join(HERE, "printers")))
NOZZLES = sorted(os.listdir(os.path.join(HERE, "nozzles")))
FILAMENTS = sorted(f[:-5] for f in os.listdir(os.path.join(HERE, "filaments")) if f.endswith(".json"))


def load(*parts):
    p = os.path.join(HERE, *parts)
    if not os.path.exists(p):
        return None
    with open(p) as fh:
        return json.load(fh)


def merge(*layers):
    out, meta = {}, {}
    for layer in layers:
        for k, v in (layer or {}).items():
            (meta if k.startswith("_") else out)[k] = v
    return out, meta


def compose(printer, nozzle, filament, brick=False):
    """Return dict(machine, process, filament, meta) of flat Orca profiles."""
    m, mm = merge(load("base", "machine.json"), load("printers", printer, "machine.json"), load("nozzles", nozzle, "machine.json"))
    pname = m.pop("name")
    mname = f"{pname} {nozzle} nozzle"
    m.update(type="machine", name=mname, from_="user")
    m["from"] = m.pop("from_"); m["instantiation"] = "true"; m["inherits"] = ""
    m["printer_settings_id"] = mname

    layers = [load("base", "process.json"), load("printers", printer, "process.json"), load("nozzles", nozzle, "process.json")]
    if not brick:  # brick layers are on in base/process.json; the switch off applies the opt-out overlay
        layers.append(load("overlays", "no_brick_layers.json"))
    # a filament may need process settings of its own (ASA/ABS: always a brim against warping); its `_process` wins
    layers.append((load("filaments", f"{filament}.json") or {}).get("_process"))
    p, pm = merge(*layers)
    pn = f"{pname} {nozzle} nozzle{' brick' if brick else ''} process"
    p.update({"type": "process", "name": pn, "from": "user", "instantiation": "true", "inherits": "",
              "compatible_printers": [""], "print_settings_id": pn})

    f, fm = merge(load("base", "filament.json"), load("filaments", f"{filament}.json"),
                  load("printers", printer, "filaments", f"{filament}.json"))
    fn = f"{filament.upper()} @{pname} {nozzle}"
    f.update({"type": "filament", "name": fn, "from": "user", "instantiation": "true", "inherits": "",
              "compatible_printers": [""], "filament_settings_id": [fn]})
    meta = {"machine": mm, "process": pm, "filament": fm, "printer": printer, "nozzle": nozzle, "filament_id": filament, "brick": brick}
    return {"machine": m, "process": p, "filament": f, "meta": meta}


def combos(brick_opts=(False, True)):
    for p in PRINTERS:
        for n in NOZZLES:
            for f in FILAMENTS:
                for b in brick_opts:
                    yield p, n, f, b


def write(res, outdir, tag):
    os.makedirs(outdir, exist_ok=True)
    for kind in ("machine", "process", "filament"):
        with open(os.path.join(outdir, f"{tag}.{kind}.json"), "w") as fh:
            json.dump(res[kind], fh, indent=2, ensure_ascii=False); fh.write("\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--printer", choices=PRINTERS); ap.add_argument("--nozzle", choices=NOZZLES)
    ap.add_argument("--filament", choices=FILAMENTS); ap.add_argument("--brick", action="store_true")
    ap.add_argument("--all", action="store_true"); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.all:
        for p, n, f, b in combos():
            write(compose(p, n, f, b), a.out, f"{p}_{n}_{f}{'_brick' if b else ''}")
    elif a.printer and a.nozzle and a.filament:
        write(compose(a.printer, a.nozzle, a.filament, a.brick), a.out, f"{a.printer}_{a.nozzle}_{a.filament}{'_brick' if a.brick else ''}")
    else:
        ap.error("give --all or --printer/--nozzle/--filament")


if __name__ == "__main__":
    sys.exit(main())
