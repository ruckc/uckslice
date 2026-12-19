#!/usr/bin/env bash
# Headless slice of a 20mm cube with brick layers (staggered_perimeters) ON and OFF.
# Usage: ./slice-test.sh [image] [outdir]     (needs only docker)
set -euo pipefail
IMAGE=${1:-uckslice-orca:brick-f3b0c40}
OUT=$(realpath -m "${2:-./out}")
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$OUT"; cp "$HERE/test-cube-20mm.stl" "$OUT/cube.stl"

cat > "$OUT/inner.sh" <<'INNER'
set -eu
P=/opt/orca/resources/profiles/Creality
M="$P/machine/Creality Ender-3 V3 KE 0.4 nozzle.json"
Q="$P/process/0.20mm Standard @Creality Ender3V3KE.json"
F="$P/filament/Creality Generic PLA @Ender-3V3-all.json"
for mode in on off; do
  v=0; [ "$mode" = on ] && v=1
  # Only ONE process file may be passed to --load-settings, so inject the key into a copy
  # of the (vendor, inheriting) process profile.
  sed "s/\"name\": \"0.20mm Standard @Creality Ender3V3KE\",/&\"staggered_perimeters\": \"$v\",/" "$Q" > /work/proc_$mode.json
  # No display needed for --slice; Orca exits when done. (Under xvfb-run, --help hangs; avoid.)
  /opt/orca/bin/orca-slicer --slice 0 \
     --load-settings "$M;/work/proc_$mode.json" --load-filaments "$F" \
     --outputdir /work/out_$mode /work/cube.stl
  cp /work/out_$mode/plate_1.gcode /work/cube_brick_$mode.gcode
done
INNER

docker run --rm -v "$OUT:/work" --entrypoint sh "$IMAGE" /work/inner.sh >"$OUT/slice.log" 2>&1 || { tail -20 "$OUT/slice.log"; exit 1; }
for m in on off; do
  echo "brick $m: $(grep -m1 '^; staggered_perimeters' "$OUT/cube_brick_$m.gcode")  $(wc -l < "$OUT/cube_brick_$m.gcode") lines"
done
echo "inner-wall Z values (brick on, first layers):"
awk '/^G1 .*Z/{match($0,/Z[0-9.]+/); z=substr($0,RSTART,RLENGTH)} $0==";TYPE:Inner wall"{f=1;next} /^;TYPE/{f=0} f&&/^G1 .*E/{print z}' "$OUT/cube_brick_on.gcode" | sort -u | head -8 | tr '\n' ' '; echo
