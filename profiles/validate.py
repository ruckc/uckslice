#!/usr/bin/env python3
"""Validate uckslice profile fragments and every composed printer x nozzle x filament (x brick) set.

Checks
  * every key is a real OrcaSlicer option (known_keys.txt, extracted from Orca's PrintConfig.cpp),
    plus the brick-layer extension key `staggered_perimeters` (Orca PR #8181, unmerged) and "_" metadata keys
  * value shapes (filament options are arrays of strings, process options scalars, machine per-extruder arrays)
  * nozzle rule: layer_height, initial_layer_print_height, max_layer_height <= 80% of nozzle diameter
  * temperatures within the printer's limits (fragment `_limits`)
  * printer-specific safety rules (Ender 5: accel <= 500, retraction <= 1.5 mm, no linear advance,
    G28 in start gcode (Klipper; mesh once the CR Touch is on), probe TODO present; bed within firmware size)
  * brick overlay preconditions (Orca PR #8181)
Exit status 1 on any error; warnings (untested nozzles, unverified printers) never fail the run.

Usage: python3 -I validate.py [--quiet]
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import compose  # noqa: E402

EXTENSION_KEYS = {"staggered_perimeters"}
META_KEYS = {"type", "name", "from", "instantiation", "inherits", "setting_id", "version", "compatible_printers",
             "compatible_prints", "compatible_printers_condition", "compatible_prints_condition",
             "filament_settings_id", "print_settings_id", "printer_settings_id", "printer_model", "printer_variant"}
GENERATED = re.compile(r"^(machine_max_(speed|acceleration|jerk)_(x|y|z|e)|machine_max_acceleration_(extruding|retracting|travel)|"
                       r"filament_(retraction_length|retraction_speed|deretraction_speed|retract_.*|retraction_.*|wipe|wipe_distance|z_hop|z_hop_types|"
                       r"settings_id|vendor|type|cost|density|diameter|flow_ratio|soluble|max_volumetric_speed|start_gcode|end_gcode))$")
ARRAY_MACHINE = re.compile(r"^(machine_max_.*|nozzle_diameter|nozzle_type|retraction_length|retraction_speed|deretraction_speed|"
                           r"retract_.*|retraction_minimum_travel|wipe|z_hop|min_layer_height|max_layer_height|extruder_offset|extruder_colour|"
                           r"machine_min_.*|printable_area)$")
STRING_ARRAY_EXCEPT = {"retract_when_changing_layer", "retract_before_wipe", "retract_restart_extra", "retract_length_toolchange"}

RULES = {  # per-printer hard rules (from issue #4 firmware comment / issue #5)
    "ender5": dict(bed=(230, 225), height=300, max_accel=500, max_retract=1.5, no_pa=True, gcode_order=["G28"],
                   todo_marker="TODO(issue #4)"),
    "a350": dict(bed=(320, 350), height=330, max_accel=None, max_retract=2.0, no_pa=False, gcode_order=["G28"], todo_marker="TODO(issue #5)"),
}

errors, warnings = [], []
NOZZLE_MARGIN_C = 15  # print targets stay this far under the firmware max_temp (_limits.nozzle_max_c)

def err(m): errors.append(m)
def warn(m): warnings.append(m)

def known_keys():
    ks = set()
    with open(os.path.join(HERE, "known_keys.txt")) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#"):
                ks.add(line)
    return ks

KNOWN = known_keys()
def key_ok(k): return k in KNOWN or k in META_KEYS or k in EXTENSION_KEYS or GENERATED.match(k)

def fnum(x):
    return float(str(x).rstrip("%"))

def check_fragment(path, d):
    t = d.get("type")
    if t not in ("machine", "process", "filament"):
        err(f"{path}: bad/missing type {t!r}")
    for k in d:
        if not k.startswith("_") and not key_ok(k):
            err(f"{path}: unknown Orca key {k!r}")

def check_shapes(tag, res):
    for kind, d in (("machine", res["machine"]), ("process", res["process"]), ("filament", res["filament"])):
        for k, v in d.items():
            if k in ("compatible_printers", "compatible_prints"):
                continue
            if kind == "filament":
                if not (isinstance(v, list) and all(isinstance(i, str) for i in v)) and k not in META_KEYS:
                    err(f"{tag}: filament {k} must be array of strings")
            elif kind == "process":
                if not isinstance(v, str):
                    err(f"{tag}: process {k} must be a string")
            else:
                if k in META_KEYS or k in ("machine_start_gcode", "machine_end_gcode", "change_filament_gcode", "machine_pause_gcode",
                                           "layer_change_gcode", "before_layer_change_gcode", "gcode_flavor", "printable_height",
                                           "use_relative_e_distances", "single_extruder_multi_material", "printer_technology",
                                           "support_chamber_temp_control", "support_air_filtration", "auxiliary_fan"):
                    if not isinstance(v, str):
                        err(f"{tag}: machine {k} must be a string")
                elif not (isinstance(v, list) and all(isinstance(i, str) for i in v)):
                    err(f"{tag}: machine {k} must be array of strings")

def check_combo(printer, nozzle, fil, brick):
    res = compose.compose(printer, nozzle, fil, brick)
    tag = f"{printer}/{nozzle}/{fil}{'/brick' if brick else ''}"
    m, p, f, meta = res["machine"], res["process"], res["filament"], res["meta"]
    check_shapes(tag, res)
    nd = float(nozzle)
    if abs(float(m["nozzle_diameter"][0]) - nd) > 1e-9:
        err(f"{tag}: nozzle_diameter mismatch")
    cap = round(nd * 0.8 + 1e-9, 4)
    lh, ilh = fnum(p["layer_height"]), fnum(p["initial_layer_print_height"])
    mx = fnum(m["max_layer_height"][0])
    for name, v in (("layer_height", lh), ("initial_layer_print_height", ilh), ("max_layer_height", mx)):
        if v > cap:
            err(f"{tag}: {name} {v} > 80% of nozzle ({cap})")
    if fnum(m["min_layer_height"][0]) > lh:
        err(f"{tag}: min_layer_height above layer_height")
    for w in ("line_width", "outer_wall_line_width", "inner_wall_line_width", "top_surface_line_width", "sparse_infill_line_width"):
        if not (0.95 * nd <= fnum(p[w]) <= 1.3 * nd):
            err(f"{tag}: {w}={p[w]} outside 95%..130% of nozzle")
    # printer limits
    lim = meta["machine"].get("_limits", {})
    bed_max, noz_max = lim.get("bed_max_c"), lim.get("nozzle_max_c")
    # nozzle_max_c is the firmware max_temp: a target at the limit shuts Klipper down on the first overshoot
    # ("ADC out of range", Ender 5 job 9 at 260/260), so print targets keep NOZZLE_MARGIN_C below it
    for k in ("nozzle_temperature", "nozzle_temperature_initial_layer"):
        if noz_max and fnum(f[k][0]) > noz_max - NOZZLE_MARGIN_C:
            err(f"{tag}: {k} {f[k][0]} > hotend max {noz_max} - {NOZZLE_MARGIN_C} margin")
    if noz_max and fnum(f["nozzle_temperature_range_high"][0]) > noz_max:
        err(f"{tag}: nozzle_temperature_range_high {f["nozzle_temperature_range_high"][0]} > hotend max {noz_max}")
    for k in f:
        if k.endswith("_plate_temp") or k.endswith("_plate_temp_initial_layer"):
            if bed_max and fnum(f[k][0]) > bed_max:
                err(f"{tag}: {k} {f[k][0]} > bed max {bed_max}")
    if fnum(f["nozzle_temperature_range_low"][0]) > fnum(f["nozzle_temperature"][0]):
        err(f"{tag}: nozzle_temperature below range_low")
    # printer rules
    r = RULES[printer]
    xs = [pt.split("x") for pt in m["printable_area"]]
    mxx, mxy = max(float(a) for a, _ in xs), max(float(b) for _, b in xs)
    if mxx > r["bed"][0] or mxy > r["bed"][1] or any(float(a) < 0 or float(b) < 0 for a, b in xs):
        err(f"{tag}: printable_area exceeds {r['bed']}")
    if fnum(m["printable_height"]) > r["height"]:
        err(f"{tag}: printable_height exceeds {r['height']}")
    if lim.get("retract_max_mm") not in (None, r["max_retract"]):
        err(f"{tag}: _limits.retract_max_mm {lim.get('retract_max_mm')} != {r['max_retract']}")
    if fnum(m["retraction_length"][0]) > r["max_retract"]:
        err(f"{tag}: retraction_length > {r['max_retract']}")
    # a filament change (overprinting) retracts by this much; Orca's default is 10 mm
    if fnum(m.get("retract_length_toolchange", ["10"])[0]) > r["max_retract"]:
        err(f"{tag}: retract_length_toolchange > {r['max_retract']}")
    if "OVERPRINT_TOOLCHANGE" not in m.get("change_filament_gcode", ""):
        err(f"{tag}: change_filament_gcode must be the overprint marker (docs/overprint.md)")
    if f.get("filament_is_support") != ["0"]:
        err(f"{tag}: filament_is_support must be ['0'] (Orca refuses a multi-filament slice without it)")
    if r["max_accel"]:
        for k in ("machine_max_acceleration_x", "machine_max_acceleration_y", "machine_max_acceleration_extruding", "machine_max_acceleration_travel"):
            if any(fnum(x) > r["max_accel"] for x in m[k]):
                err(f"{tag}: {k} > firmware cap {r['max_accel']}")
        for k in ("default_acceleration", "initial_layer_acceleration", "outer_wall_acceleration", "inner_wall_acceleration",
                  "top_surface_acceleration", "travel_acceleration", "bridge_acceleration"):
            if fnum(p[k]) > r["max_accel"]:
                err(f"{tag}: {k} {p[k]} > firmware cap {r['max_accel']}")
    sg = m["machine_start_gcode"]
    if r["no_pa"]:
        if "M900" in sg or "M900" in m["machine_end_gcode"]:
            err(f"{tag}: M900 (linear advance K) must not be emitted until calibrated")
        if f["enable_pressure_advance"][0] != "0":
            err(f"{tag}: pressure advance enabled but K is uncalibrated")
    pos = -1
    for g in r["gcode_order"]:
        i = sg.find(g, pos + 1)
        if i < 0:
            err(f"{tag}: start gcode missing {g!r} (in order {r['gcode_order']})")
            break
        pos = i
    if r["todo_marker"] not in sg:
        err(f"{tag}: start gcode lost {r['todo_marker']} probe/verification TODO")
    # brick layers (on in base/process.json; overlays/no_brick_layers.json turns them off)
    if brick:
        if p.get("staggered_perimeters") != "1":
            err(f"{tag}: brick layers did not enable staggered_perimeters")
        if abs(lh - ilh) > 1e-9:
            err(f"{tag}: brick needs initial_layer_print_height == layer_height")
        if p["top_surface_line_width"] != p["outer_wall_line_width"]:
            err(f"{tag}: brick needs top_surface_line_width == outer_wall_line_width")
        if p["wall_generator"] != "arachne" or p["spiral_mode"] != "0":
            err(f"{tag}: brick needs arachne and spiral_mode 0")
        if int(p["wall_loops"]) < 2:
            err(f"{tag}: brick needs wall_loops >= 2")
    elif p.get("staggered_perimeters", "0") != "0":
        err(f"{tag}: staggered_perimeters still on with brick layers off")
    # warnings
    st = compose.load("nozzles", nozzle, "machine.json").get("_status")
    if st == "untested":
        warn(f"{printer}/{nozzle}: nozzle UNTESTED")
    if compose.load("printers", printer, "machine.json").get("_status") == "unverified":
        warn(f"{printer}: printer profile UNVERIFIED (no real print yet)")

def main():
    quiet = "--quiet" in sys.argv
    base = HERE
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d != "derived_templates"]  # derived-profile templates are not fragments
        for fn in sorted(files):
            if fn.endswith(".json") and fn != "settings_catalog.json":
                path = os.path.join(root, fn)
                try:
                    check_fragment(os.path.relpath(path, base), json.load(open(path)))
                except json.JSONDecodeError as e:
                    err(f"{path}: invalid JSON: {e}")
    n = 0
    for p, nz, f, b in compose.combos():
        try:
            check_combo(p, nz, f, b); n += 1
        except KeyError as e:
            err(f"{p}/{nz}/{f}: missing required key {e}")
    for w in sorted(set(warnings)):
        if not quiet:
            print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    print(f"checked {n} composed sets; {len(errors)} error(s), {len(set(warnings))} warning(s)")
    return 1 if errors else 0

if __name__ == "__main__":
    sys.exit(main())
