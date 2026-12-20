#!/usr/bin/env bash
# Slice a cube with every composed profile set (printer x nozzle x filament x brick on/off)
# through the pinned Orca image. Usage: ./slice-matrix.sh [image] [workdir]
set -euo pipefail
IMAGE=${1:-uckslice-orca:brick-f3b0c40}
W=$(realpath -m "${2:-./matrix-out}")
HERE=$(cd "$(dirname "$0")" && pwd)
rm -rf "$W"; mkdir -p "$W"
python3 -I "$HERE/../../profiles/compose.py" --all --out "$W" >/dev/null
cp "$HERE/test-cube-20mm.stl" "$W/cube.stl"; cp "$HERE/slice-matrix-inner.sh" "$W/run.sh"
docker run --rm -v "$W:/w" --entrypoint sh "$IMAGE" /w/run.sh | tee "$W/results.txt"
! grep -q '^FAIL' "$W/results.txt"
