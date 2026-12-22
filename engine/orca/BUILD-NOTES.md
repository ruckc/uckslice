# Orca engine with brick layers (issue #1)

Pinned: OrcaSlicer PR #8181 "Brick Layers / Staggered Perimeter" (OPEN, unmerged, base main),
head commit `f3b0c40d703c2ba2f8df77c0e3df41c2b1eeaebd` (reports itself as OrcaSlicer 2.3.2-dev).
Fork JonasMerrell/OrcaSlicer (`claude/brick-layers`) was not evaluated.

## Setting
`staggered_perimeters` (bool, label "Stagger perimeters", process preset, experimental).
Appears in the G-code config footer as `; staggered_perimeters = 1`.
Scope: PERIMETERS ONLY. Odd inner walls (`inset_idx % 2 == 1`) are printed at half-layer Z offsets
and after the even walls (wall order forced); outer wall, infill, top/bottom surfaces stay on
normal layer Z. Infill is NOT staggered. Verified in sliced G-code: inner walls at Z .3/.5/.7..,
outer wall and sparse infill only at .2/.4/.6.. (`samples/`).

## Build
    docker buildx build -t uckslice-orca:brick-f3b0c40 \
      --build-arg DEPS_JOBS=12 --build-arg ORCA_JOBS=12 engine/orca        # local, native arch
Stages: base -> deps-src/deps (cache key: DEPS_SHA) ; orca-src -> orca-build (cache key: ORCA_SHA);
runtime. Bump `ORCA_SHA` (and `ORCA_REF` if not a PR head) to move Orca; deps stay cached.
ccache lives in a BuildKit cache mount (`orca-ccache-<arch>`).

Multi-arch: same Dockerfile; build natively on each arch (preferred, see
`.github/workflows/orca-engine.yml`: amd64 + `ubuntu-24.04-arm` runners, merged manifest).
Manual alternatives:
  * on the Pi (native): `docker buildx build --platform linux/arm64 --cache-from type=registry,ref=ghcr.io/ruckc/uckslice-orca:buildcache-arm64 --cache-to type=registry,ref=ghcr.io/ruckc/uckslice-orca:buildcache-arm64,mode=max --build-arg DEPS_JOBS=3 --build-arg ORCA_JOBS=2 -t ... --push engine/orca`
    (Pi has 7.6 GB RAM and no swap: keep ORCA_JOBS<=2.)
  * QEMU (any host): `docker run --privileged --rm tonistiigi/binfmt --install arm64` then
    `--platform linux/arm64`. Expect a very slow compile; arm64 was NOT built/tested in this spike.

## Problems found
1. `automake` is needed by the deps build (MPFR uses autoreconf); upstream apt list omits it.
2. PR head GUI code does not compile: duplicate `bool have_arachne` in
   `src/slic3r/GUI/ConfigManipulation.cpp` (bad merge of main). `fix-pr8181-gui.patch` deletes the
   second declaration. Re-check/drop the patch when bumping the pin.
3. `-DSLIC3R_GUI=OFF` (true headless) does NOT build: `src/OrcaSlicer.cpp` includes wx/GUI headers.
   So the GUI is built and run; the CLI `--slice` needs no X display (verified), but xvfb is kept in
   the runtime image as a fallback. `xvfb-run orca-slicer --help` hangs; the entrypoint is therefore
   best overridden to call `/opt/orca/bin/orca-slicer` directly for slicing.
. FFmpeg (deps) needs `nasm` for its x86 assembly (configure fails without it on amd64); it is in the base apt list.

## CLI used (see slice-test.sh)
    orca-slicer --slice 0 --load-settings "<machine.json>;<process.json>" \
        --load-filaments "<filament.json>" --outputdir OUT cube.stl
Only one process file is accepted in `--load-settings`; the brick toggle is injected as
`"staggered_perimeters": "1|0"` into a copy of the process profile. Vendor profiles with
`inherits` load fine from `/opt/orca/resources/profiles`. Custom setting files need `"from":"user"`.

## Measurements (amd64, 16 cores, WSL2, -j12/14)
Deps stage ~7 min cold; Orca compile ~7.5 min with deps cached (cold ccache). Image 1.24 GB.

## WebKitGTK and GStreamer stand-ins
orca-slicer links WebKitGTK (web panels) and GStreamer (camera view) because the GUI is built in (see 3. above); the
slicer CLI never calls them. The `stubs` stage (`gen-stubs.sh`) builds stand-in libraries with the same SONAMEs that
export exactly the symbols orca-slicer imports (127 on amd64: 126 functions that print and abort, and
`_gst_debug_min`, zero). The runtime image installs neither package. Checked on amd64: cube, temperature tower, first
layer and #3DBenchy on the Ender 5 and A350 profiles give identical G-code (timestamp aside) with the real libraries
and with the stand-ins; `ldd -r` resolves every symbol. If Orca ever calls one, the slice aborts with
`uckslice: <symbol> called, but <lib> is a stand-in`.
