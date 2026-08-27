# One image contains the Wanglab control plane and the DSH/Terminal runtime.
# The pinned OpenTerminal layer is the only external runtime base; all WangH
# code and the DSH source are built in this file so a clean host needs one
# `docker build` invocation.
ARG OPEN_TERMINAL_BASE_IMAGE=ghcr.io/open-webui/open-terminal@sha256:ee855702c25308da58d036880e6a33f2be630123c44c58dbd874c20425b012f2
ARG BUILD_HASH=dev-build

FROM ${OPEN_TERMINAL_BASE_IMAGE} AS open-terminal-source

USER root

# OpenTerminal is kept as the execution substrate, while its Python surface
# is replaced by the checked-in Wanglab adapter.  The base image still owns
# the system tools, tini and the non-root `user` account.
RUN rm -rf /app/open_terminal /usr/local/lib/python3.12/site-packages/open_terminal
COPY wangh/open-terminal/open_terminal /usr/local/lib/python3.12/site-packages/open_terminal
COPY wangh/open-terminal/entrypoint.sh /app/entrypoint.sh
RUN chmod 0755 /app/entrypoint.sh \
    && chmod -R a+rX /usr/local/lib/python3.12/site-packages/open_terminal \
    && chown -R root:root /usr/local/lib/python3.12/site-packages/open_terminal

USER user
WORKDIR /home/user
ENTRYPOINT ["/usr/bin/tini", "--", "/app/entrypoint.sh"]
CMD ["run"]

FROM open-terminal-source AS dsh-build

USER root
WORKDIR /opt/deepseek-harness

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        git \
        make \
        g++ \
    && npm install --global pnpm@11.7.0 \
    && rm -rf /var/lib/apt/lists/*

COPY wangh/dsh/package.json \
     wangh/dsh/pnpm-lock.yaml \
     wangh/dsh/pnpm-workspace.yaml \
     wangh/dsh/tsconfig*.json \
     wangh/dsh/tsdown.config.ts \
     ./
COPY wangh/dsh/vendor ./vendor
COPY wangh/dsh/packages ./packages
COPY wangh/dsh/apps ./apps
COPY wangh/dsh/native ./native
COPY wangh/dsh/patches ./patches
COPY wangh/dsh/scripts ./scripts
COPY wangh/dsh/website ./website

RUN --mount=type=cache,id=wanglab-dsh-pnpm,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile
RUN pnpm build:lib:host
RUN pnpm build:lib:client
RUN pnpm build:web
# The web profile loads the DSH base bundle's plugin graph at runtime. Injected
# workspace deploy preserves the complete graph (including peer-backed service
# providers) in the portable runtime; legacy deploy silently drops those nodes.
# Build scripts are limited to this checked-in, locked workspace and are needed
# for node-pty/koffi native artifacts in the terminal path.
RUN pnpm --config.inject-workspace-packages=true \
    --config.dangerously-allow-all-builds=true \
    deploy --filter @deepseek-ai/dsh --prod /opt/dsh-runtime
# The Web profile resolves its static entry through the deployed frontend
# package. Keep this assertion next to deploy so a reordered build cannot
# produce an image that starts but fails during DSH plugin loading.
RUN test -n "$(find /opt/dsh-runtime/node_modules/.pnpm \
    -path '*/node_modules/@deepseek-ai/dsh-web-frontend/dist/index.html' \
    -print -quit)"

FROM open-terminal-source AS runtime-base

USER root
WORKDIR /opt/wangh

RUN cp /app/entrypoint.sh /app/open-terminal-entrypoint.sh \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        poppler-utils \
        tesseract-ocr \
        tesseract-ocr-chi-sim \
        tesseract-ocr-chi-tra \
        tini \
        curl \
        jq \
    && rm -rf /var/lib/apt/lists/*

COPY --from=dsh-build /opt/dsh-runtime /opt/dsh-runtime
# pnpm deploy preserves `link:` vendored packages as links into the source
# workspace.  Ship only the two small vendored trees those links require.
COPY --from=dsh-build /opt/deepseek-harness/vendor/cosmokit /opt/deepseek-harness/vendor/cosmokit
COPY --from=dsh-build /opt/deepseek-harness/vendor/schemastery /opt/deepseek-harness/vendor/schemastery

RUN ln -s /opt/dsh-runtime/lib/bin.js /usr/local/bin/dsh \
    && chmod 0755 /opt/dsh-runtime/lib/bin.js \
    # Make every first-party package visible from the installation root.
    # DSH still creates the per-profile fallback at runtime.
    && for package_scope in deepseek-ai wanglab-ai; do \
         mkdir -p "/opt/dsh-runtime/node_modules/@$package_scope"; \
         for package_dir in /opt/dsh-runtime/node_modules/.pnpm/@${package_scope}+*/node_modules/@${package_scope}/*; do \
           if [ -f "$package_dir/package.json" ]; then \
             package_name="${package_dir##*/}"; \
             link="/opt/dsh-runtime/node_modules/@$package_scope/$package_name"; \
             if [ ! -e "$link" ] && [ ! -L "$link" ]; then \
               ln -s "$package_dir" "$link"; \
             fi; \
           fi; \
         done; \
       done

COPY wangh/runtime/gateway.py ./
COPY wangh/runtime/wanglab-executor-fs.mjs ./
COPY wangh/runtime/wanglab-executor-subprocess.mjs ./
COPY wangh/runtime/wanglab-search-provider.mjs ./
COPY wangh/runtime/wanglab.patch.yml ./wanglab.patch.yml
COPY wangh/runtime/entrypoint.sh /app/entrypoint.sh
COPY wangh/runtime/prepare-dsh-modules.sh /opt/wangh/prepare-dsh-modules.sh

RUN ln -s /opt/dsh-runtime/node_modules /opt/wangh/node_modules \
    && chmod 0755 /app/entrypoint.sh /app/open-terminal-entrypoint.sh /opt/wangh/prepare-dsh-modules.sh \
    && chown -R user:user /opt/dsh-runtime /opt/deepseek-harness /opt/wangh

USER user
ENV HOME=/home/user \
    DSH_HOME=/home/user/.wangh \
    AGENT_WORKSPACE=/home/user/workspace \
    OPEN_TERMINAL_FILE_BROWSER_ROOT=/home/user/workspace \
    DSH_PERMISSION_MODE=danger-full-access \
    DSH_TELEMETRY_DISABLED=1
RUN dsh --version
WORKDIR /home/user/workspace

EXPOSE 8000
ENTRYPOINT ["/usr/bin/tini", "--", "/app/entrypoint.sh"]

FROM node:22-alpine3.20 AS web-build

ARG BUILD_HASH=dev-build
WORKDIR /src
RUN apk add --no-cache git
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm CYPRESS_INSTALL_BINARY=0 npm ci --legacy-peer-deps
COPY . .
ENV APP_BUILD_HASH=${BUILD_HASH}
RUN npm run build

FROM node:22-alpine3.20 AS agent-worker-build

WORKDIR /src/agent-runtime
COPY agent-runtime/package.json agent-runtime/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --omit=dev --ignore-scripts
COPY agent-runtime/src ./src

FROM runtime-base AS wanglab

USER root
ARG BUILD_HASH=dev-build
ARG BUILD_VERSION=0.6.0-rc.15

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        libmariadb-dev \
        ffmpeg \
        libsm6 \
        libxext6 \
        zstd \
        xfsprogs \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /tmp/wanglab-requirements.txt
RUN python3 -m pip install --no-cache-dir --upgrade pip \
    && python3 -m pip install --no-cache-dir -r /tmp/wanglab-requirements.txt \
    && rm -f /tmp/wanglab-requirements.txt

COPY --from=web-build /src/build /app/build
COPY --from=web-build /src/VERSION_NOTES.md /app/VERSION_NOTES.md
COPY --from=web-build /src/package.json /app/package.json
COPY --from=agent-worker-build /src/agent-runtime /app/agent-runtime
COPY backend /app/backend

# Install the Wanglab Terminals orchestrator into the same runtime image. The
# checked-in backend and proxy replace upstream implementations while keeping
# the upstream package layout, migrations, and CLI intact.
COPY wangh/terminals/pyproject.toml wangh/terminals/README.md /opt/terminals/
COPY wangh/terminals/terminals /opt/terminals/terminals
COPY wangh/runtime/terminals_backend.py /opt/terminals/terminals/backends/docker.py
COPY wangh/runtime/terminals_proxy.py /opt/terminals/terminals/routers/proxy.py
RUN python3 -m pip install --no-cache-dir /opt/terminals \
    && rm -rf /opt/terminals \
    && mkdir -p /app/data

# A Terminal-created execution container uses this image with WANGLAB_ROLE=executor.
COPY --from=runtime-base /app/entrypoint.sh /app/dsh-entrypoint.sh
COPY --from=runtime-base /app/open-terminal-entrypoint.sh /app/open-terminal-entrypoint.sh
COPY --from=runtime-base /opt/wangh/prepare-dsh-modules.sh /app/prepare-dsh-modules.sh
COPY wangh/runtime/unified-entrypoint.sh /app/unified-entrypoint.sh
COPY wangh/runtime/ensure-provider-config.py /app/ensure-provider-config.py
COPY wangh/runtime/healthcheck.sh /app/healthcheck.sh

RUN chmod 0755 /app/unified-entrypoint.sh /app/ensure-provider-config.py /app/dsh-entrypoint.sh /app/prepare-dsh-modules.sh /app/healthcheck.sh \
    && chmod -R a+rX /app/backend /app/build /app/agent-runtime \
    && mkdir -p /app/backend/data /app/data \
    && chown -R user:user /app/backend /app/build /app/agent-runtime /app/data /app/VERSION_NOTES.md /app/package.json

USER user
WORKDIR /app/backend
ENV PYTHONPATH=/app/backend \
    HOME=/home/user \
    PORT=8080 \
    HOST=0.0.0.0 \
    WANGLAB_ROLE=webui \
    TERMINALS_DATABASE_URL=sqlite+aiosqlite:////app/data/terminals.db \
    BUILD_HASH=${BUILD_HASH} \
    WEBUI_BUILD_HASH=${BUILD_HASH} \
    AGENT_HARNESS_GATEWAY_URL=http://open-webui:8080 \
    DSH_TELEMETRY_DISABLED=1

EXPOSE 3000 8080 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD ["/app/healthcheck.sh"]

LABEL org.opencontainers.image.title="WanglabAI" \
      org.opencontainers.image.description="WangH control plane with embedded DSH and OpenTerminal" \
      org.opencontainers.image.source="https://github.com/ArtisanMinds/WanglabAI" \
      org.opencontainers.image.url="https://github.com/ArtisanMinds/WanglabAI" \
      org.opencontainers.image.version=${BUILD_VERSION} \
      org.opencontainers.image.revision=${BUILD_HASH}

ENTRYPOINT ["/usr/bin/tini", "--", "/app/unified-entrypoint.sh"]
