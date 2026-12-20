# syntax=docker/dockerfile:1.7
#
# OrcaSlicer + native "Staggered perimeters" (brick layers), upstream PR OrcaSlicer/OrcaSlicer#8181.
# Multi-arch (linux/amd64, linux/arm64) from this one file; see BUILD-NOTES.md.
#
# Stage graph (cache keys in brackets):
#   base       ubuntu + build apt packages                 [UBUNTU, this apt list]
#   deps-src   sparse fetch of ONLY deps/ at DEPS_SHA       [DEPS_REPO, DEPS_SHA]
#   deps       wxWidgets/boost/OCCT/... (hours on a Pi)     [base, deps-src, DEPS_JOBS]
#   orca-src   fetch of the pinned Orca commit              [ORCA_REPO, ORCA_REF, ORCA_SHA]
#   orca-build compile orca-slicer (ccache cache mount)     [deps, orca-src]
#   runtime    slim image: runtime libs + xvfb + binary     [orca-build]
#
# Bumping ORCA_SHA rebuilds only orca-src/orca-build/runtime; deps stay cached as long
# as DEPS_SHA is unchanged (bump DEPS_SHA only when upstream's deps/ changes).
# No application code (api/, web/, profiles/) is referenced by any stage here.
ARG UBUNTU=ubuntu:24.04
ARG ORCA_REPO=https://github.com/OrcaSlicer/OrcaSlicer.git
ARG ORCA_REF=pull/8181/head
ARG ORCA_SHA=f3b0c40d703c2ba2f8df77c0e3df41c2b1eeaebd
# deps/ at the commit the PR is based on / head; independent pin so Orca bumps don't invalidate it.
ARG DEPS_SHA=f3b0c40d703c2ba2f8df77c0e3df41c2b1eeaebd

# ---------------------------------------------------------------- base
FROM ${UBUNTU} AS base
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      autoconf automake build-essential ccache cmake curl ca-certificates eglexternalplatform-dev \
      extra-cmake-modules file gettext git libcurl4-openssl-dev libdbus-1-dev libglew-dev \
      libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev libgtk-3-dev libmspack-dev \
      libsecret-1-dev libspnav-dev libssl-dev libtool libudev-dev libwebkit2gtk-4.1-dev \
      m4 ninja-build pkg-config texinfo wget \
    && rm -rf /var/lib/apt/lists/*

# ---------------------------------------------------------------- deps-src
FROM base AS deps-src
ARG ORCA_REPO
ARG DEPS_SHA
WORKDIR /src
RUN git init -q . && git remote add origin "${ORCA_REPO}" \
 && git config core.sparseCheckout true && echo "/deps/" > .git/info/sparse-checkout \
 && (git fetch -q --depth 1 origin "${DEPS_SHA}" || git fetch -q --depth 1 origin pull/8181/head) \
 && git checkout -q --detach "${DEPS_SHA}" && test "$(git rev-parse HEAD)" = "${DEPS_SHA}"

# ---------------------------------------------------------------- deps
FROM base AS deps
ARG DEPS_JOBS=8
ARG TARGETARCH
WORKDIR /src
COPY --from=deps-src /src/deps ./deps
# Same flags build_linux.sh -d uses (wxWidgets on GTK3, static libs into deps/build/destdir).
RUN --mount=type=cache,id=orca-dl-${TARGETARCH},target=/src/deps/DL_CACHE \
    export CMAKE_POLICY_VERSION_MINIMUM=3.5 CMAKE_BUILD_PARALLEL_LEVEL=${DEPS_JOBS} \
 && mkdir -p deps/build \
 && cmake -S deps -B deps/build -G Ninja -DSLIC3R_PCH=ON -DDEP_WX_GTK3=ON \
      -DDESTDIR=/src/deps/build/destdir -DDEP_DOWNLOAD_DIR=/src/deps/DL_CACHE \
 && cmake --build deps/build \
 && rm -rf deps/build/dep_*

# ---------------------------------------------------------------- orca-src
FROM base AS orca-src
ARG ORCA_REPO
ARG ORCA_REF
ARG ORCA_SHA
WORKDIR /src
RUN git init -q . && git remote add origin "${ORCA_REPO}" \
 && git fetch -q --depth 1 origin "${ORCA_REF}" \
 && git checkout -q --detach "${ORCA_SHA}" && test "$(git rev-parse HEAD)" = "${ORCA_SHA}" \
 && rm -rf .git

# ---------------------------------------------------------------- orca-build
FROM base AS orca-build
ARG ORCA_JOBS=8
ARG ORCA_GUI=ON
ARG TARGETARCH
WORKDIR /src
COPY --from=orca-src /src/ ./
COPY --from=deps /src/deps/build/destdir ./deps/build/destdir
COPY fix-pr8181-gui.patch /tmp/fix.patch
# ccache cache mount survives across builds, so a bumped Orca commit recompiles only what changed.
# GUI stays ON: OrcaSlicer.cpp (the CLI entry point) includes GUI headers, so SLIC3R_GUI=OFF does not
# compile on this PR head. The CLI runs under xvfb-run. fix-pr8181-gui.patch removes a duplicate
# `bool have_arachne` that breaks the PR head's GUI build (leftover from its merge of main).
# Mirrors build_linux.sh -s, minus PCH (bad for ccache) and the RAM check.
RUN --mount=type=cache,id=orca-ccache-${TARGETARCH},target=/ccache \
    export CCACHE_DIR=/ccache CCACHE_MAXSIZE=5G CMAKE_POLICY_VERSION_MINIMUM=3.5 \
 && (patch -p1 -N < /tmp/fix.patch || true) \
 && cmake -S . -B build -G "Ninja Multi-Config" -DSLIC3R_GUI=${ORCA_GUI} -DSLIC3R_GTK=3 -DSLIC3R_PCH=OFF \
      -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
      -DCMAKE_PREFIX_PATH=/src/deps/build/destdir/usr/local -DSLIC3R_STATIC=1 \
      -DBBL_RELEASE_TO_PUBLIC=1 -DBBL_INTERNAL_TESTING=0 \
 && cmake --build build --config Release --target OrcaSlicer -j${ORCA_JOBS} \
 && ccache -s | head -5 \
 && mkdir -p /out/bin && cp build/src/Release/orca-slicer /out/bin/ \
 && cp -rL resources /out/resources && strip /out/bin/orca-slicer

# ---------------------------------------------------------------- runtime
FROM ${UBUNTU} AS runtime
ARG DEBIAN_FRONTEND=noninteractive
ARG ORCA_SHA
LABEL org.opencontainers.image.title="uckslice-orca" orca.sha="${ORCA_SHA}" orca.pr="8181"
RUN apt-get update && apt-get install -y --no-install-recommends \
      libgtk-3-0t64 libwebkit2gtk-4.1-0 libglew2.2 libcurl4t64 libsecret-1-0 libdbus-1-3 libspnav0 \
      libgl1 libegl1 libglu1-mesa libgl1-mesa-dri libmspack0t64 \
      libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 \
      xvfb xauth ca-certificates libcap2-bin \
    # enzarb's CI builder cannot register layers carrying file capabilities (security.capability xattr),
    # e.g. gst-ptp-helper; strip them in the same layer. Nothing here needs file capabilities.
    && (getcap -r /usr /bin /sbin 2>/dev/null | cut -d' ' -f1 | xargs -r -n1 setcap -r) \
    && apt-get purge -y libcap2-bin && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*
COPY --from=orca-build /out /opt/orca
ENV ORCA=/opt/orca/bin/orca-slicer LIBGL_ALWAYS_SOFTWARE=1
WORKDIR /work
ENTRYPOINT ["xvfb-run","-a","/opt/orca/bin/orca-slicer"]
