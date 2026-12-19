#!/usr/bin/env python3
"""Fake orca-slicer: records args + loaded settings, writes a .gcode into --outputdir."""
import json, os, sys
a = sys.argv[1:]
out = a[a.index("--outputdir") + 1]
settings = a[a.index("--load-settings") + 1].split(";")
loaded = {p: json.load(open(p)) for p in settings + [a[a.index("--load-filaments") + 1]]}
if os.environ.get("FAKE_ORCA_FAIL"):
    print("boom", file=sys.stderr); sys.exit(3)
os.makedirs(out, exist_ok=True)
open(os.path.join(out, "plate_1.gcode"), "w").write("; fake gcode\nG28\n")
log = os.environ.get("FAKE_ORCA_LOG")
if log:
    open(log, "w").write(json.dumps({"argv": a, "loaded": list(loaded.values())}))
print("sliced")
