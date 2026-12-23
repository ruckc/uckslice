# syntax=docker/dockerfile:1
# App image: the pre-built Orca engine image (rebuilt only when the Orca pin changes)
# plus the Python API and the baked-in profiles. Build context is the repo root:
#   docker build -f api/Dockerfile -t uckslice-api .
ARG ORCA_IMAGE=ghcr.io/ruckc/uckslice-orca:latest
FROM ${ORCA_IMAGE} AS orca

# Stand-ins for WebKitGTK and GStreamer, made for this engine's binary (engine/orca/gen-stubs.sh): orca-slicer links
# them for the desktop app's web panels and camera view, the slicer CLI never calls them. The real libraries are
# installed here only to read their symbols; the image ships neither. (GStreamer sets a file capability on
# gst-ptp-helper, which enzarb's builder can't handle: strip it in the same layer.)
FROM ubuntu:24.04 AS orca-stubs
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends binutils gcc libc6-dev libcap2-bin \
      libwebkit2gtk-4.1-0 libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 \
    && (getcap -r / 2>/dev/null | sed 's/ [^ ]*$//' | xargs -r -d '\n' -n1 setcap -r) \
    && rm -rf /var/lib/apt/lists/*
COPY --from=orca /opt/orca/bin/orca-slicer /tmp/orca-slicer
COPY engine/orca/gen-stubs.sh /usr/local/bin/
RUN gen-stubs.sh /tmp/orca-slicer /out/stubs \
      libwebkit2gtk-4.1.so.0 libjavascriptcoregtk-4.1.so.0 libgstreamer-1.0.so.0 libgstbase-1.0.so.0 libgstvideo-1.0.so.0

FROM orca
COPY --from=orca-stubs /out/stubs /opt/orca/stubs
# recorded on every slice job (catalog: which slicer build made this G-code); CI passes the engine digest
ARG ORCA_IMAGE
ENV UCKSLICE_ENGINE_IMAGE=${ORCA_IMAGE}
ARG DEBIAN_FRONTEND=noninteractive
ARG UPGRADE_EPOCH=unset
# WebKitGTK and GStreamer are stand-ins (orca-stubs above), so neither is installed: the check fails the build if
# either comes back or if any library or symbol Orca needs is missing (the binary is BIND_NOW).
# apt-get upgrade takes Ubuntu security updates (UPGRADE_EPOCH, the UTC date from CI, reruns it daily despite the layer
# cache). /opt/orca/resources/web holds the desktop GUI's HTML pages and bundled JS (swiper etc.); headless --slice never
# loads it, so it is removed to drop those packages' CVEs.
RUN echo "upgrade epoch ${UPGRADE_EPOCH}" && apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates libgomp1 libxft2 libglu1-mesa libgl1 libxinerama1 libxfixes3 libxcursor1 \
    && echo /opt/orca/stubs > /etc/ld.so.conf.d/orca-stubs.conf && ldconfig \
    && ! dpkg -l | grep -iE '^ii +(libwebkit|libjavascriptcore|libgstreamer|gstreamer)' \
    && ldd -r /opt/orca/bin/orca-slicer > /tmp/ldd.txt 2>&1 && ! grep -E 'not found|undefined symbol' /tmp/ldd.txt && rm /tmp/ldd.txt \
    && rm -rf /opt/orca/resources/web \
    && rm -rf /var/lib/apt/lists/* && python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app
# dependencies first (cached unless pyproject changes): install the declared dependency list only,
# so the layer does not depend on the package layout
COPY api/pyproject.toml ./
RUN python3 -c "import tomllib;print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > /tmp/req.txt \
    && pip install --no-cache-dir -r /tmp/req.txt
COPY api/uckslice ./uckslice
COPY api/config ./config
RUN pip install --no-cache-dir --no-deps .
COPY profiles /profiles
# #3DBenchy (CreativeTools, CC0 1.0, public domain): the official single-part STL, pinned by commit and checksum,
# offered as a calibration model. Without the file the app just doesn't offer it.
ADD --checksum=sha256:6ab57f1c3f8e86bc3cbd302c6fa6270acf06277c6335454e922419c25d42e97e \
    https://raw.githubusercontent.com/CreativeTools/3DBenchy/b542785f9642ab39db8a778a0ccc934b3ebd829a/Single-part/3DBenchy.stl \
    /app/assets/3DBenchy.stl
# ADD --chmod would also apply to the directory it creates (no x bit: the app user couldn't reach the file)
RUN chmod 755 /app/assets && chmod 644 /app/assets/3DBenchy.stl
ENV UCKSLICE_DATA_DIR=/data UCKSLICE_PROFILES_DIR=/profiles UCKSLICE_PRINTERS_FILE=/app/config/printers.yaml \
    ORCA_BIN=/opt/orca/bin/orca-slicer ORCA_XVFB=0
VOLUME /data
EXPOSE 8000
ENTRYPOINT []
# --- non-root runtime (Pod Security "restricted"; see docs/deploy-enzarb.md) -----------------------------------
# Fixed UID/GID 10001. The app writes only to /data (volume) and /tmp (tmpfs/emptyDir); the rest of the image is
# read-only-safe. HOME=/tmp so GTK/Orca/XDG config+cache land on the writable tmp. ORCA slicing needs no display.
RUN groupadd -g 10001 uckslice && useradd -u 10001 -g 10001 -M -d /tmp -s /usr/sbin/nologin uckslice \
    && mkdir -p /data && chown 10001:10001 /data
ENV HOME=/tmp XDG_CONFIG_HOME=/tmp/.config XDG_CACHE_HOME=/tmp/.cache XDG_RUNTIME_DIR=/tmp/run PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["uvicorn", "uckslice.main:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
