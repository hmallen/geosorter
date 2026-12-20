FROM node:24-bookworm-slim AS web
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-trixie AS build
WORKDIR /opt/geosorter
RUN pip install --no-cache-dir uv==0.11.30
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src/geosorter/ src/geosorter/
COPY --from=web /build/src/geosorter/webui/ src/geosorter/webui/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM python:3.13-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates ffmpeg libimage-exiftool-perl hugin-tools enblend enfuse \
    && rm -rf /var/lib/apt/lists/*

ARG GEOSORTER_UID=1000
RUN useradd --uid "$GEOSORTER_UID" --user-group --home-dir /data geosorter \
    && install -d -o geosorter -g geosorter /data
WORKDIR /opt/geosorter
ENV PATH="/opt/geosorter/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    GEOSORTER_CONFIG=/data/geosorter.toml XDG_DATA_HOME=/data XDG_CACHE_HOME=/data/cache
COPY --from=build /opt/geosorter/.venv .venv
COPY LICENSE packaging/docker/serve.py ./
# Docker seeds a new named volume from this directory, preserving later edits.
COPY --chown=geosorter:geosorter packaging/docker/defaults.toml /data/geosorter.toml
USER geosorter
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=5m \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/api/auth', timeout=3).close()"]
CMD ["python", "serve.py"]
