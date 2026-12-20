# syntax=docker/dockerfile:1
# App image: the pre-built Orca engine image (rebuilt only when the Orca pin changes)
# plus the Python API and the baked-in profiles. Build context is the repo root:
#   docker build -f api/Dockerfile -t uckslice-api .
ARG ORCA_IMAGE=ghcr.io/ruckc/uckslice-orca:latest
FROM ${ORCA_IMAGE}
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/* && python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /app
# dependencies first (cached unless pyproject changes), then code
COPY api/pyproject.toml ./
RUN for p in engine mcp auth migrations; do mkdir -p uckslice/$p && touch uckslice/$p/__init__.py; done && touch uckslice/__init__.py && pip install --no-cache-dir . && rm -rf uckslice
COPY api/uckslice ./uckslice
COPY api/config ./config
RUN pip install --no-cache-dir --no-deps .
COPY profiles /profiles
ENV UCKSLICE_DATA_DIR=/data UCKSLICE_PROFILES_DIR=/profiles UCKSLICE_PRINTERS_FILE=/app/config/printers.yaml \
    ORCA_BIN=/opt/orca/bin/orca-slicer ORCA_XVFB=0
VOLUME /data
EXPOSE 8000
ENTRYPOINT []
CMD ["uvicorn", "uckslice.main:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
