# syntax=docker/dockerfile:1
# App image: the pre-built Orca engine image (rebuilt only when the Orca pin changes)
# plus the Python API and the baked-in profiles. Build context is the repo root:
#   docker build -f api/Dockerfile -t uckslice-api .
ARG ORCA_IMAGE=ghcr.io/ruckc/uckslice-orca:latest
FROM ${ORCA_IMAGE}
# recorded on every slice job (catalog: which slicer build made this G-code); CI passes the engine digest
ARG ORCA_IMAGE
ENV UCKSLICE_ENGINE_IMAGE=${ORCA_IMAGE}
ARG DEBIAN_FRONTEND=noninteractive
ARG UPGRADE_EPOCH=unset
# The published engine image lacks GStreamer/WebKit (purging libcap2-bin there removed them), so install them here.
# libgstreamer1.0-0 depends on libcap2-bin and sets file capabilities on gst-ptp-helper; enzarb's builder cannot pull
# layers with file capabilities, so strip them in the same layer. Never purge libcap2-bin. The ldd check fails the build
# if any library Orca needs is missing.
# apt-get upgrade takes Ubuntu security updates (UPGRADE_EPOCH, the UTC date from CI, reruns it daily despite the layer
# cache). /opt/orca/resources/web holds the desktop GUI's HTML pages and bundled JS (swiper etc.); headless --slice never
# loads it, so it is removed to drop those packages' CVEs.
RUN echo "upgrade epoch ${UPGRADE_EPOCH}" && apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates \
      libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 libwebkit2gtk-4.1-0 libcap2-bin \
    && (getcap -r / 2>/dev/null | sed 's/ [^ ]*$//' | xargs -r -d '\n' -n1 setcap -r) \
    && test -z "$(getcap -r / 2>/dev/null)" \
    && ldd /opt/orca/bin/orca-slicer > /tmp/ldd.txt && ! grep 'not found' /tmp/ldd.txt && rm /tmp/ldd.txt \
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
