#!/usr/bin/env python3
"""Generate profiles/settings_catalog.json from the pinned OrcaSlicer source (issue #22).

Inputs (all fetched from the commit pinned by ORCA_SHA in engine/orca/Dockerfile):
  src/libslic3r/PrintConfig.cpp   option definitions: label, tooltip, type, enum values/labels, min, max, sidetext (unit),
                                  default, mode (visibility), multiline/readonly
  src/libslic3r/Preset.cpp        s_Preset_{print,filament,printer,machine_limits}_options -> scope
  src/slic3r/GUI/Tab.cpp          TabPrint / TabFilament / TabPrinter page + option-group layout -> category / group / order

Scope:  process (Tab print / print options), filament, machine (printer + machine limits + extruder options).
Level:  taken straight from Orca's ConfigOptionDef::mode (the Simple/Advanced/Develop selector in Orca's UI):
        comSimple (default) -> "basic", comAdvanced -> "advanced", comDevelop -> "expert".
Only options that are shown on a TabPrint/TabFilament/TabPrinter page get "ui": true (the rest stay in the
catalog so overrides can still address them, but the settings panel hides them).

Usage:
  python3 -I profiles/gen_catalog.py                       # fetch pinned sources, write profiles/settings_catalog.json
  python3 -I profiles/gen_catalog.py --src DIR             # use local copies of the three files (offline)
  python3 -I profiles/gen_catalog.py --sha <sha> --out X   # other commit / output
"""
import argparse
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FILES = {"PrintConfig.cpp": "src/libslic3r/PrintConfig.cpp", "Preset.cpp": "src/libslic3r/Preset.cpp",
         "Tab.cpp": "src/slic3r/GUI/Tab.cpp"}
RAW = "https://raw.githubusercontent.com/OrcaSlicer/OrcaSlicer/{sha}/{path}"
LEVEL = {"comSimple": "basic", "comAdvanced": "advanced", "comDevelop": "expert"}
BASE_TYPE = {"Float": "float", "Int": "int", "Bool": "bool", "String": "string", "Percent": "percent", "FloatOrPercent": "percent",
             "Enum": "enum", "Point": "list", "Point3": "list"}
STR_LIT = re.compile(r'"((?:[^"\\]|\\.)*)"')


EXTENSION_KEYS = {"staggered_perimeters"}  # brick layers, Orca PR #8181 (same as validate.py)


def known_keys():
    with open(os.path.join(HERE, "known_keys.txt")) as fh:
        return {l.strip() for l in fh if l.strip() and not l.startswith("#")}


def pinned_sha():
    for line in open(os.path.join(ROOT, "engine/orca/Dockerfile")):
        m = re.match(r"\s*ARG\s+ORCA_SHA=([0-9a-f]{40})", line)
        if m:
            return m.group(1)
    sys.exit("ORCA_SHA not found in engine/orca/Dockerfile")


def fetch(sha, src_dir):
    out = {}
    for name, path in FILES.items():
        if src_dir:
            out[name] = open(os.path.join(src_dir, name), encoding="utf-8").read()
        else:
            with urllib.request.urlopen(RAW.format(sha=sha, path=path), timeout=60) as r:
                out[name] = r.read().decode("utf-8")
    return out


def unescape(s):
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    return (s.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"').replace("\\\\", "\\")).strip()


def read_expr(text, i):
    """Return (expression text, index after ';') starting at i; ';' inside strings is ignored."""
    j, depth, in_s = i, 0, False
    while j < len(text):
        c = text[j]
        if in_s:
            if c == "\\":
                j += 1
            elif c == '"':
                in_s = False
        elif c == '"':
            in_s = True
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == ";" and depth <= 0:
            return text[i:j], j + 1
        j += 1
    return text[i:], len(text)


def strip_comments(t):
    t = re.sub(r"/\*.*?\*/", "", t, flags=re.S)
    out = []
    for line in t.split("\n"):
        # drop // comments that are not inside a string
        in_s, cut = False, None
        k = 0
        while k < len(line):
            c = line[k]
            if in_s:
                if c == "\\":
                    k += 1
                elif c == '"':
                    in_s = False
            elif c == '"':
                in_s = True
            elif c == "/" and line[k:k + 2] == "//":
                cut = k
                break
            k += 1
        out.append(line if cut is None else line[:cut])
    return "\n".join(out)


def literal_text(expr):
    return unescape("".join(STR_LIT.findall(expr)))


def enum_maps(text):
    """static_map name -> ordered [(key, constant)]"""
    maps = {}
    for m in re.finditer(r"static t_config_enum_values s_keys_map_(\w+)\s*\{(.*?)\};", text, re.S):
        maps[m.group(1)] = re.findall(r'\{\s*"([^"]*)"\s*,\s*(\w+)\s*\}', m.group(2))
    return maps


def parse_defs(text):
    text = strip_comments(text)
    maps = enum_maps(text)
    head = re.compile(r'\bdef\s*=\s*this->add(?:_nullable)?\(\s*"(\w+)"\s*,\s*(co\w+)\s*\)')
    heads = list(head.finditer(text))
    defs = {}
    for n, h in enumerate(heads):
        block = text[h.end(): heads[n + 1].start() if n + 1 < len(heads) else len(text)]
        key, co = h.group(1), h.group(2)
        d = {"key": key, "co": co, "enum_values": [], "enum_labels": [], "fields": {}}
        for m in re.finditer(r"\bdef->(\w+)\s*=(?!=)", block):
            expr, _ = read_expr(block, m.end())
            d["fields"].setdefault(m.group(1), expr.strip())
        for m in re.finditer(r"\bdef->enum_(values|labels)\.(?:push_back|emplace_back)\s*\(", block):
            expr, _ = read_expr(block, m.end() - 1)
            d["enum_" + m.group(1)].append(literal_text(expr))
        km = re.search(r"enum_keys_map\s*=\s*&(?:ConfigOptionEnum<(\w+)>::get_enum_values\(\)|s_keys_map_(\w+))", block)
        d["keys_map"] = (km.group(1) or km.group(2)) if km else None
        dm = re.search(r"set_default_value\(\s*new\s+ConfigOption(\w+)\s*[\(\{](.*?)[\)\}]\s*\)\s*;", block, re.S)
        d["default"] = (dm.group(1), dm.group(2).strip()) if dm else None
        defs[key] = d
    return defs, maps


def default_value(d, maps):
    if not d["default"]:
        return None
    kind, raw = d["default"]
    if kind in ("Float", "Int", "Percent", "FloatOrPercent"):
        m = re.fullmatch(r"\s*(-?\d+(?:\.\d*)?(?:[eE]-?\d+)?)\s*(?:,\s*(true|false))?\s*", raw)
        if not m:
            return None
        v = float(m.group(1))
        if kind == "Int":
            return int(v)
        v = int(v) if v == int(v) and kind != "Float" else v
        return v
    if kind == "Bool":
        return {"true": True, "false": False}.get(raw.strip())
    if kind == "String":
        return literal_text(raw) if STR_LIT.search(raw) or raw.strip() == "" else None
    if kind == "Enum":
        const = raw.strip()
        for k, c in maps.get(d["keys_map"] or "", []):
            if c == const:
                return k
    return None


def num(s):
    if s is None:
        return None
    s = s.strip()
    try:
        v = float(s)
    except ValueError:
        return None
    if v in (float("inf"), float("-inf")) or abs(v) > 1e12:
        return None
    return int(v) if v == int(v) else v


def preset_lists(text):
    text = strip_comments(text)
    out = {}
    for name in ("print", "filament", "machine_limits", "printer"):
        m = re.search(r"s_Preset_%s_options\s*\{(.*?)\};" % name, text, re.S)
        out[name] = re.findall(r'"(\w+)"', m.group(1)) if m else []
    return out


def parse_tabs(text):
    """key -> (class, page, group, order) for the first appearance inside TabPrint/TabFilament/TabPrinter build functions."""
    text = strip_comments(text)
    spans = []  # (cls, start, end)
    fn = list(re.finditer(r"^void (\w+)::(\w+)\s*\(", text, re.M))
    for i, m in enumerate(fn):
        end = fn[i + 1].start() if i + 1 < len(fn) else len(text)
        if m.group(1) in ("TabPrint", "TabFilament", "TabPrinter") and m.group(2).startswith("build"):
            spans.append((m.group(1), m.start(), end))
    layout, order = {}, 0
    tok = re.compile(r'add_options_page\(\s*(?:L\("([^"]+)"\)|(\w+))|new_optgroup\(\s*(?:L\("([^"]+)"\)|(\w+))|'
                     r'(?:append_single_option_line|get_option)\(\s*"(\w+?)(?:#\d+)?"')
    for cls, a, b in spans:
        page = group = None
        for m in tok.finditer(text, a, b):
            if m.group(1) or m.group(2):
                page, group = m.group(1) or "Extruder", None
            elif m.group(3) or m.group(4):
                group = m.group(3) or m.group(4)
            else:
                k = m.group(5)
                if k not in layout and page:
                    order += 1
                    layout[k] = (cls, page, group or page, order)
    return layout


def build(srcs, sha):
    defs, maps = parse_defs(srcs["PrintConfig.cpp"])
    lists = preset_lists(srcs["Preset.cpp"])
    layout = parse_tabs(srcs["Tab.cpp"])
    scope_of = {}
    for scope, names in (("process", lists["print"]), ("filament", lists["filament"]),
                         ("machine", lists["printer"] + lists["machine_limits"])):
        for k in names:
            scope_of.setdefault(k, scope)
    cls_scope = {"TabPrint": "process", "TabFilament": "filament", "TabPrinter": "machine"}
    settings, dropped = {}, []
    known = known_keys()
    for key, d in defs.items():
        lay = layout.get(key)
        scope = scope_of.get(key) or (cls_scope[lay[0]] if lay else None)
        if scope is None:
            continue
        f = d["fields"]
        co = d["co"]
        vector = co.endswith("s") and co[2:-1] in BASE_TYPE
        base = co[2:-1] if vector else co[2:]
        if co == "coStrings":
            typ = "list"
        elif co == "coPoints":
            typ = "list"
        else:
            typ = BASE_TYPE.get(base, "string")
        values = list(d["enum_values"])
        labels = list(d["enum_labels"])
        if not values and d["keys_map"] and d["keys_map"] in maps:
            values = [k for k, _ in maps[d["keys_map"]]]
        if values and typ in ("enum", "string", "int", "float"):
            if typ != "enum" and "enum_open" not in f.get("gui_type", "") and "select" not in f.get("gui_type", ""):
                values = []
        if values and typ != "enum" and base != "Point":
            typ = "enum"
        if labels and len(labels) != len(values):
            labels = []
        if values and not labels:
            labels = list(values)
        entry = {
            "key": key,
            "label": literal_text(f.get("label", "")) or key.replace("_", " ").capitalize(),
            "tooltip": literal_text(f.get("tooltip", "")),
            "category": lay[1] if lay else (literal_text(f.get("category", "")) or "Other"),
            "group": lay[2] if lay else "Other",
            "type": typ,
            "vector": bool(vector),
            "scope": scope,
            "level": LEVEL.get(f.get("mode", "comSimple").strip(), "basic"),
            "ui": bool(lay),
            "order": lay[3] if lay else 100000,
        }
        if typ == "enum" or values:
            entry["enum"] = [{"value": v, "label": l} for v, l in zip(values, labels)]
            if typ != "enum":
                entry["editable"] = True
        for fld in ("min", "max"):
            v = num(f.get(fld))
            if v is not None:
                entry[fld] = v
        unit = literal_text(f.get("sidetext", ""))
        if unit:
            entry["unit"] = unit
        if typ == "percent" and "unit" not in entry:
            entry["unit"] = "%"
        dv = default_value(d, maps)
        if dv is not None and not vector:
            entry["default"] = dv
        if f.get("multiline", "").strip() == "true":
            entry["multiline"] = True
        if f.get("readonly", "").strip() == "true":
            entry["readonly"] = True
        if key not in known and key not in EXTENSION_KEYS:
            dropped.append(key)  # exists at the pinned commit but not in known_keys.txt (validate.py would reject it)
            continue
        settings[key] = entry
    ordered = dict(sorted(settings.items(), key=lambda kv: (kv[1]["order"], kv[0])))
    for e in ordered.values():
        e.pop("order")
    return {
        "source": {"repo": "OrcaSlicer/OrcaSlicer", "sha": sha, "files": list(FILES.values()),
                   "generator": "profiles/gen_catalog.py",
                   "dropped_not_in_known_keys": sorted(dropped)},
        "levels": ["basic", "advanced", "expert"],
        "level_note": "Orca ConfigOptionDef::mode: comSimple -> basic, comAdvanced -> advanced, comDevelop -> expert",
        "settings": ordered,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sha", default=None, help="Orca commit (default: ORCA_SHA from engine/orca/Dockerfile)")
    ap.add_argument("--src", default=None, help="directory holding local PrintConfig.cpp, Preset.cpp, Tab.cpp")
    ap.add_argument("--out", default=os.path.join(HERE, "settings_catalog.json"))
    a = ap.parse_args()
    sha = a.sha or pinned_sha()
    cat = build(fetch(sha, a.src), sha)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(cat, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    n = len(cat["settings"])
    ui = sum(1 for s in cat["settings"].values() if s["ui"])
    print(f"wrote {a.out}: {n} settings ({ui} shown in Orca tabs) @ {sha[:10]}")


if __name__ == "__main__":
    main()
