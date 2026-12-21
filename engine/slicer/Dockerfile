# syntax=docker/dockerfile:1.7
#
# uckslicer: stateless slicing service = libslic3r (ruckc/OrcaSlicer fork, no GUI) + C shim + Rust HTTP server.
# Context: engine/slicer. Stage graph and what invalidates each (so an app change never rebuilds Orca):
#   base      build tools                                       [this apt list]
#   deps-src  sparse fetch of the fork's deps/ at DEPS_SHA       [ORCA_REPO, DEPS_SHA]
#   deps      Boost/TBB/OCCT/OpenCV/... (about 6 min, 14 cores)  [base, deps-src]
#   lib       libslic3r from the fork at ORCA_SHA                [deps, ORCA_SHA]
#   shim      libuckslicer.so (C ABI over libslic3r)             [lib, shim/]
#   rust      the HTTP server                                    [shim, server/]
#   runtime   ubuntu + libuckslicer.so + server (no X11/GL/wx)   [shim, rust]
ARG UBUNTU=ubuntu:24.04
ARG ORCA_REPO=https://github.com/ruckc/OrcaSlicer.git
ARG ORCA_REF=uckslice/v2.5.4
ARG ORCA_SHA=517282e836d44bfb8b65124932889ce65c0e0722
ARG DEPS_SHA=517282e836d44bfb8b65124932889ce65c0e0722

FROM ${UBUNTU} AS base
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      autoconf automake build-essential ccache cmake curl ca-certificates file gettext git libcurl4-openssl-dev \
      libssl-dev libtool m4 ninja-build pkg-config texinfo wget python3 \
    && rm -rf /var/lib/apt/lists/*

FROM base AS deps-src
ARG ORCA_REPO
ARG DEPS_SHA
WORKDIR /src
RUN git init -q . && git remote add origin "${ORCA_REPO}" \
 && git config core.sparseCheckout true && echo "/deps/" > .git/info/sparse-checkout \
 && git fetch -q --depth 1 origin "${DEPS_SHA}" \
 && git checkout -q --detach "${DEPS_SHA}" && test "$(git rev-parse HEAD)" = "${DEPS_SHA}"

FROM base AS deps
ARG DEPS_JOBS=14
WORKDIR /src
COPY --from=deps-src /src/deps ./deps
RUN --mount=type=cache,id=uck-dl,target=/src/deps/DL_CACHE \
    export CMAKE_POLICY_VERSION_MINIMUM=3.5 CMAKE_BUILD_PARALLEL_LEVEL=${DEPS_JOBS} \
 && cmake -S deps -B deps/build -G Ninja -DDESTDIR=/src/deps/build/destdir -DDEP_DOWNLOAD_DIR=/src/deps/DL_CACHE \
 && ninja -C deps/build dep_Assimp dep_Blosc dep_Boost dep_CGAL dep_CURL dep_Cereal dep_Draco dep_EXPAT dep_Eigen \
      dep_GMP dep_JPEG dep_MPFR dep_NLopt dep_OCCT dep_OpenCV dep_OpenEXR dep_OpenSSL dep_OpenVDB dep_PNG dep_Qhull \
      dep_SLVS dep_TBB dep_ZLIB dep_libnoise \
 && rm -rf deps/build/dep_*

FROM base AS orca-src
ARG ORCA_REPO
ARG ORCA_REF
ARG ORCA_SHA
WORKDIR /src
RUN git init -q . && git remote add origin "${ORCA_REPO}" \
 && git fetch -q --depth 1 origin "${ORCA_REF}" \
 && git checkout -q --detach "${ORCA_SHA}" && test "$(git rev-parse HEAD)" = "${ORCA_SHA}" \
 && rm -rf .git

FROM deps AS lib
ARG ORCA_JOBS=14
WORKDIR /src
COPY --from=orca-src /src/ ./
RUN --mount=type=cache,id=uck-ccache,target=/ccache \
    export CCACHE_DIR=/ccache CCACHE_MAXSIZE=5G CMAKE_POLICY_VERSION_MINIMUM=3.5 \
 && cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DSLIC3R_GUI=OFF -DSLIC3R_LIB_ONLY=1 -DSLIC3R_PCH=OFF \
      -DSLIC3R_STATIC=1 -DORCA_BUILD_PYTHON_STUBGEN_MODULE=OFF -DBBL_RELEASE_TO_PUBLIC=1 -DBBL_INTERNAL_TESTING=0 \
      -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
      -DCMAKE_PREFIX_PATH=/src/deps/build/destdir/usr/local \
 && cmake --build build --target libslic3r -j${ORCA_JOBS}

FROM lib AS shim
COPY shim /src/src/uck
RUN echo 'add_subdirectory(uck)' >> /src/src/CMakeLists.txt \
 && cmake -S . -B build >/dev/null && cmake --build build --target uckslicer -j14 \
 && mkdir -p /out && cp build/src/uck/libuckslicer.so /out/ && strip --strip-unneeded /out/libuckslicer.so \
 && ! ldd /out/libuckslicer.so | grep -Ei 'libX|libGL|libwx|libgtk'

FROM base AS rust
RUN curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
ENV PATH=/root/.cargo/bin:$PATH
WORKDIR /app
COPY server/Cargo.toml server/build.rs ./
RUN mkdir src && echo 'fn main(){}' > src/main.rs && echo '' > src/ffi.rs
COPY --from=shim /out/libuckslicer.so /out/
ENV UCK_LIB_DIR=/out
# dependency layer (rebuilds only when Cargo.toml changes); the stub cannot link the real lib, so only fetch+compile deps
RUN cargo fetch && cargo build --release --bins 2>&1 | tail -3 || true
COPY server/src ./src
RUN touch src/main.rs src/ffi.rs && cargo build --release && cp target/release/uckslicer-server /out/

FROM ${UBUNTU} AS runtime
ARG DEBIAN_FRONTEND=noninteractive
RUN groupadd -g 10001 uck && useradd -u 10001 -g 10001 -d /tmp -s /usr/sbin/nologin uck
COPY --from=rust /out/uckslicer-server /usr/local/bin/uckslicer-server
COPY --from=shim /out/libuckslicer.so /usr/local/lib/libuckslicer.so
ENV LD_LIBRARY_PATH=/usr/local/lib HOME=/tmp TMPDIR=/tmp UCK_LISTEN=0.0.0.0:8080
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/uckslicer-server"]
