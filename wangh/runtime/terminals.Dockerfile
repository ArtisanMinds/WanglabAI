# syntax=docker/dockerfile:1
FROM python:3.12.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TERMINALS_ENABLE_UI=False

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends xfsprogs \
    && rm -rf /var/lib/apt/lists/*

COPY wangh/terminals/pyproject.toml wangh/terminals/README.md ./
COPY wangh/terminals/terminals ./terminals
COPY wangh/runtime/terminals_backend.py ./terminals/backends/docker.py
COPY wangh/runtime/terminals_proxy.py ./terminals/routers/proxy.py

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install . \
    && mkdir -p /app/data

EXPOSE 3000
ENTRYPOINT ["terminals"]
CMD ["serve"]
