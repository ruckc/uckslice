FROM python:3.12-slim
# xvfb for headless OrcaSlicer (ORCA_XVFB=1); multi-arch (arm64 ok)
RUN apt-get update && apt-get install -y --no-install-recommends xvfb xauth && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml ./
COPY uckslice ./uckslice
RUN pip install --no-cache-dir .
COPY config ./config
ENV UCKSLICE_DATA_DIR=/data UCKSLICE_PROFILES_DIR=/profiles UCKSLICE_PRINTERS_FILE=/app/config/printers.yaml \
    ORCA_BIN=/opt/orca/orca-slicer ORCA_XVFB=1
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "uckslice.main:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000"]
