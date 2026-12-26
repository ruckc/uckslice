#!/bin/bash
# Stand-in shared libraries for what orca-slicer links but the slicer CLI never uses (WebKitGTK, GStreamer: the
# desktop app's web panels and camera view). The binary is linked with BIND_NOW, so every symbol it imports must
# resolve at load time; each stand-in exports exactly the symbols orca-slicer imports from that library, with the
# same SONAME. Functions print what was called and abort, so any real use fails loudly instead of misbehaving.
# Data symbols are zero-filled (GStreamer's _gst_debug_min = GST_LEVEL_NONE).
#
#   gen-stubs.sh <orca-slicer binary> <output dir> <soname>...
# Needs: the real libraries installed (for symbol types and sizes), binutils, gcc.
set -euo pipefail
bin=$1 out=$2
shift 2
mkdir -p "$out"
work=$(mktemp -d)
nm -D --undefined-only "$bin" | awk '{print $2}' | sed 's/@.*//' | sort -u > "$work/und"
# to a file first: `ldconfig -p | grep -m1` closes the pipe early, and under pipefail ldconfig's SIGPIPE (exit 141)
# failed the build whenever grep won the race
ldconfig -p > "$work/ldconfig"
for so in "$@"; do
  real=$(grep -m1 -P "\t${so//./\\.} " "$work/ldconfig" | sed 's/.*=> //')
  [ -n "$real" ] || { echo "gen-stubs: $so is not installed" >&2; exit 1; }
  readelf -W --dyn-syms "$real" | awk '$7 != "UND" && NF >= 8 {print $8, $4, $3}' | sed 's/@[^ ]*//' \
    | sort -u | awk 'NR == FNR {u[$1]; next} ($1 in u)' "$work/und" - > "$work/syms"
  c="$work/$so.c"
  cat > "$c" <<EOF
#include <stdio.h>
#include <stdlib.h>
static void uckslice_stub(const char *sym) {
  fprintf(stderr, "uckslice: %s called, but $so is a stand-in (see engine/orca/gen-stubs.sh)\n", sym);
  abort();
}
EOF
  n=0
  while read -r sym type size; do
    case $type in
      FUNC) echo "void $sym(void) { uckslice_stub(\"$sym\"); }" ;;
      OBJECT) echo "char $sym[$((size))] __attribute__((aligned(16)));" ;;
      *) echo "gen-stubs: $so: unsupported symbol type $type for $sym" >&2; exit 1 ;;
    esac
    n=$((n + 1))
  done < "$work/syms" >> "$c"
  gcc -shared -fPIC -O2 -Wl,-soname,"$so" -o "$out/$so" "$c"
  echo "gen-stubs: $so: $(wc -l < "$work/syms") symbols"
done
rm -rf "$work"
