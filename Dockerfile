# syntax=docker/dockerfile:1

ARG OPEN_TERMINAL_BASE_IMAGE=ghcr.io/open-webui/open-terminal@sha256:b3d522abeb4cf62a4cdbdc63575bb8631205b361bcfab9052131b1f951f7ba19
ARG BUILD_HASH
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG TESSERACT_DEBIAN_MIRROR=http://deb.debian.org
ARG EXECUTOR_DEBIAN_MIRROR
ARG DSH_NPM_REGISTRY=https://registry.npmjs.org/

FROM node:24.22.3-bookworm-slim AS node-runtime

FROM node-runtime AS tesseract-build
ARG TESSERACT_DEBIAN_MIRROR
RUN sed -i "s|http://deb.debian.org|${TESSERACT_DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends build-essential ca-certificates cmake curl \
        libarchive-dev libcurl4-openssl-dev libleptonica-dev libtiff-dev ninja-build pkg-config
COPY wangh/runtime/build-tesseract.sh /tmp/build-tesseract.sh
RUN sh /tmp/build-tesseract.sh

FROM python:3.12-slim-bookworm AS pdf-ocr-python

FROM scratch AS web-immutable

FROM scratch AS ocr-sources

FROM tesseract-build AS pdf-ocr-build
COPY --from=pdf-ocr-python /usr/local/ /usr/local/
COPY wangh/runtime/build-pdf-ocr.sh /tmp/build-pdf-ocr.sh
ARG PIP_INDEX_URL
RUN --mount=type=bind,from=ocr-sources,target=/opt/wangh/ocr-sources sh /tmp/build-pdf-ocr.sh

FROM ${OPEN_TERMINAL_BASE_IMAGE} AS open-terminal-source

USER root
RUN rm -r /app/open_terminal /usr/local/lib/python3.12/site-packages/open_terminal
COPY wangh/open-terminal/pyproject.toml wangh/open-terminal/README.md /tmp/wangh-open-terminal/
COPY wangh/open-terminal/open_terminal /tmp/wangh-open-terminal/open_terminal/
ARG PIP_INDEX_URL
RUN python3 -m pip install --no-cache-dir "striprtf>=0.0.26" \
    && python3 -m pip install --no-cache-dir --no-deps /tmp/wangh-open-terminal \
    && rm -r /tmp/wangh-open-terminal
COPY wangh/open-terminal/entrypoint.sh /app/entrypoint.sh
RUN chmod 0755 /app/entrypoint.sh \
    && chmod -R a+rX /usr/local/lib/python3.12/site-packages/open_terminal \
    && chown -R root:root /usr/local/lib/python3.12/site-packages/open_terminal

USER user
WORKDIR /home/user
ENTRYPOINT ["/usr/bin/tini", "--", "/app/entrypoint.sh"]
CMD ["run"]

FROM node-runtime AS dsh-build

USER root
WORKDIR /opt/deepseek-harness
ARG DSH_NPM_REGISTRY
ARG TESSERACT_DEBIAN_MIRROR
RUN sed -i "s|http://deb.debian.org|${TESSERACT_DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        git \
        musl-tools \
        python3 \
    && npm install --global --registry="$DSH_NPM_REGISTRY" pnpm@11.28.5 \
    && find /var/lib/apt/lists -mindepth 1 -delete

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
COPY wangh/dsh/python/sdk-runtime ./python/sdk-runtime
COPY wangh/dsh/benchmarks ./benchmarks
COPY wangh/dsh/patches ./patches
COPY wangh/dsh/scripts ./scripts
COPY wangh/dsh/docs ./docs
COPY wangh/dsh/website ./website

RUN --mount=type=cache,id=wanglab-dsh-pnpm,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile --registry="$DSH_NPM_REGISTRY"
RUN pnpm --dir native/system build:native \
    && launcher="native/system/packages/$(node -p 'process.platform + "-" + process.arch')/bin/landlock-run" \
    && test -n "$launcher" \
    && install -m 0755 "$launcher" /opt/landlock-run
COPY wangh/deploy/upstreams.json /opt/wangh-upstreams.json
COPY wangh/dsh/snapshots ./snapshots
RUN DSH_CLIENT_COMMIT_HASH="$(node -p 'require("/opt/wangh-upstreams.json").sources.dsh.commit')" \
    DSH_CLIENT_TITLE=WanglabAI pnpm run build
RUN --mount=type=cache,id=wanglab-dsh-pnpm,target=/root/.local/share/pnpm/store \
    pnpm --config.inject-workspace-packages=true \
    --config.dangerously-allow-all-builds=true \
    --registry="$DSH_NPM_REGISTRY" \
    deploy --filter dsh-python-runtime-closure --prod /opt/dsh-runtime
RUN test -n "$(find /opt/dsh-runtime/node_modules/.pnpm \
    -path '*/node_modules/@deepseek-ai/dsh-web-frontend/dist/index.html' \
    -print -quit)"
RUN rg="$(find /opt/dsh-runtime/node_modules/.pnpm \
    -path '*/node_modules/@vscode/ripgrep-*/bin/rg' -type f -print -quit)" \
    && test -n "$rg" \
    && install -m 0755 "$rg" /opt/rg

FROM python:3.12-slim-bookworm AS dsh-worker

USER root
WORKDIR /opt/wangh
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
# Keep Uvicorn's legacy WS drain lock for concurrent send/close under backpressure.
ARG TESSERACT_DEBIAN_MIRROR
RUN sed -i "s|http://deb.debian.org|${TESSERACT_DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        libstdc++6 \
        tini \
    && groupadd --gid 1000 user \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/bash user \
    && find /var/lib/apt/lists -mindepth 1 -delete
ARG PIP_INDEX_URL
RUN python3 -m pip install --no-cache-dir \
        fastapi==0.135.1 \
        httpx==0.28.1 \
        python-multipart==0.0.22 \
        'uvicorn[standard]==0.41.0' \
        'websockets==15.0.1'

COPY --chown=user:user --from=dsh-build /opt/dsh-runtime /opt/dsh-runtime
COPY wangh/dsh/packages/client/ui-primitives/MESSAGE_COPY_LICENSE.md /usr/local/share/licenses/dsh-message-copy-enhance/LICENSE
COPY wangh/dsh/packages/client/ui-primitives/src/SIDEBAR_LICENSE.md /usr/local/share/licenses/dsh-sidebar/LICENSE
COPY --chown=user:user --from=dsh-build /opt/deepseek-harness/vendor/cosmokit /opt/deepseek-harness/vendor/cosmokit
COPY --chown=user:user --from=dsh-build /opt/deepseek-harness/vendor/schemastery /opt/deepseek-harness/vendor/schemastery
COPY --from=dsh-build /opt/landlock-run /opt/landlock-run
RUN ln -s /opt/dsh-runtime/node_modules/@deepseek-ai/dsh/lib/bin.js /usr/local/bin/dsh \
    && chmod 0755 /opt/dsh-runtime/node_modules/@deepseek-ai/dsh/lib/bin.js \
    && for package_scope in deepseek-ai vscode wanglab-ai; do \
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
       done \
    && ln -s /opt/dsh-runtime/node_modules /opt/wangh/node_modules

COPY --chown=user:user --chmod=0644 wangh/runtime/gateway.py ./gateway.py
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab-gateway-auth.mjs ./wanglab-gateway-auth.mjs
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab-executor-fs.mjs ./wanglab-executor-fs.mjs
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab-executor-attachments.mjs ./wanglab-executor-attachments.mjs
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab-executor-workspace.mjs ./wanglab-executor-workspace.mjs
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab-executor-subprocess.mjs ./wanglab-executor-subprocess.mjs
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab-executor-spill.mjs ./wanglab-executor-spill.mjs
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab-attachments.mjs ./wanglab-attachments.mjs
COPY --chown=user:user --chmod=0644 wangh/runtime/wanglab.patch.yml ./wanglab.patch.yml
COPY --chown=root:root wangh/runtime/bundled-skills ./bundled-skills
RUN chmod 0755 /opt/wangh/bundled-skills \
    && chmod -R go-w,a+rX /opt/wangh/bundled-skills
COPY --chmod=0755 wangh/runtime/dsh-worker-entrypoint.sh /app/dsh-worker-entrypoint.sh
RUN mkdir -p /home/user/.wangh /home/user/workspace \
    && chown -R user:user /home/user

USER user
ENV HOME=/home/user \
    DSH_HOME=/home/user/.wangh \
    AGENT_WORKSPACE=/home/user/workspace \
    DSH_BUNDLED_SKILL_DIR=/opt/wangh/bundled-skills \
    NARB_DISABLE_NATIVE_CACHE=1 \
    WANGLAB_ROLE=dsh-worker \
    DSH_PERMISSION_MODE=workspace-write \
    DSH_TELEMETRY_DISABLED=1
WORKDIR /home/user/workspace
RUN dsh --version
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD curl --silent --fail http://127.0.0.1:8000/health >/dev/null
ARG BUILD_HASH
ARG BUILD_VERSION=0.11.0
COPY --from=node-runtime /usr/local/LICENSE /usr/local/share/licenses/node/LICENSE
LABEL org.opencontainers.image.title="WanglabAI DSH Worker" \
      org.opencontainers.image.description="Shared native DSH worker and WangH gateway" \
      org.opencontainers.image.version=${BUILD_VERSION} \
      org.opencontainers.image.revision=${BUILD_HASH}
ENTRYPOINT ["/usr/bin/tini", "--", "/app/dsh-worker-entrypoint.sh"]

FROM node:24-bookworm-slim AS executor-browser
ARG DSH_NPM_REGISTRY

RUN npm install --global --registry="$DSH_NPM_REGISTRY" --ignore-scripts --no-audit --no-fund agent-browser@0.33.2 \
    && install -m 0755 "/usr/local/lib/node_modules/agent-browser/bin/agent-browser-linux-$(node -p 'process.arch')" /opt/agent-browser \
    && /opt/agent-browser --version

FROM docker.io/projecthami/hami@sha256:b38b7dcb9d6009ff9aa737d23f4a7d5214adc76799c89e365d8b9970f3276093 AS gpu-memory-limiter

FROM open-terminal-source AS executor
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/LICENSE /usr/local/share/licenses/node/LICENSE

USER root
WORKDIR /opt/wangh
COPY --from=gpu-memory-limiter --chmod=0444 /k8s-vgpu/lib/nvidia/libvgpu.so.v2.11.1 /opt/wangh/libvgpu.so
COPY --from=gpu-memory-limiter --chmod=0444 /k8s-vgpu/LICENSE /usr/local/share/licenses/hami/LICENSE
COPY --from=executor-browser /opt/agent-browser /usr/local/bin/agent-browser
COPY --from=executor-browser /usr/local/lib/node_modules/agent-browser/LICENSE /usr/local/share/licenses/agent-browser/LICENSE
COPY --from=executor-browser /usr/local/lib/node_modules/agent-browser/cli/src/native/a11y/LICENSE-* /usr/local/share/licenses/agent-browser/
COPY --from=tesseract-build /opt/wangh/tesseract/ /opt/wangh/tesseract/
ARG TESSERACT_DEBIAN_MIRROR
ARG EXECUTOR_DEBIAN_MIRROR
RUN cp /app/entrypoint.sh /app/open-terminal-entrypoint.sh \
    && sed -i "s|http://deb.debian.org|${EXECUTOR_DEBIAN_MIRROR:-$TESSERACT_DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        bubblewrap \
        chromium \
        fonts-noto-cjk \
        fonts-noto-color-emoji \
        libreoffice-impress \
        libreoffice-writer \
        libreoffice-calc \
        fonts-crosextra-caladea \
        fonts-crosextra-carlito \
        poppler-utils \
        tesseract-ocr \
        tesseract-ocr-chi-sim \
        tesseract-ocr-chi-tra \
        tini \
    && ln -sf /opt/wangh/tesseract/bin/tesseract /usr/local/bin/tesseract \
    && tesseract --version \
    && python3 -m pip install --no-cache-dir \
        drawio2pptx==0.0.7 \
        python-docx==1.2.0 \
        python-pptx==1.0.2 \
        PyYAML==6.0.3 \
        Pillow==11.3.0 \
    && agent-browser --version \
    && find /var/lib/apt/lists -mindepth 1 -delete
COPY --from=dsh-build /opt/dsh-runtime/node_modules/@deepseek-ai/dsh-ptc-runtime-node/package.json /opt/dsh-runtime/node_modules/@deepseek-ai/dsh-ptc-runtime-node/package.json
COPY --from=dsh-build /opt/dsh-runtime/node_modules/@deepseek-ai/dsh-ptc-runtime-node/lib/process.js /opt/dsh-runtime/node_modules/@deepseek-ai/dsh-ptc-runtime-node/lib/process.js
COPY --from=dsh-build /opt/landlock-run /usr/local/bin/landlock-run
COPY --from=dsh-build /opt/rg /usr/local/bin/rg
COPY --chown=user:user --chmod=0644 wangh/runtime/gateway.py ./gateway.py
COPY --chmod=0644 wangh/runtime/browser_egress_proxy.py ./browser_egress_proxy.py
# Managed policy pins the model-driven browser to the loopback egress proxy.
COPY --chmod=0644 wangh/runtime/chromium-policy.json /etc/chromium/policies/managed/wanglab-egress.json
COPY --chmod=0644 wangh/runtime/chromium-policy.json /etc/opt/chrome/policies/managed/wanglab-egress.json
COPY --chmod=0755 wangh/runtime/executor-entrypoint.sh /app/executor-entrypoint.sh
COPY --chown=root:root wangh/runtime/bundled-skills ./bundled-skills
ARG DSH_NPM_REGISTRY
RUN python3 -c 'import PIL, watchfiles, websockets' \
    && python3 -m pip install --no-cache-dir -r /opt/wangh/bundled-skills/smart-charts/requirements.txt \
    && python3 -m pip install --no-cache-dir --no-deps \
        mss==10.2.0 PyAutoGUI==0.9.54 pyperclip==1.11.0 dbus-next==0.2.3 \
        MouseInfo==0.1.3 PyGetWindow==0.0.9 PyMsgBox==2.0.1 PyRect==0.2.0 \
        PyScreeze==1.0.1 python3-xlib==0.15 pytweening==1.2.0 websockets==15.0.1 \
    && npm ci --prefix /opt/wangh/bundled-skills/wechat-article-writer --registry="$DSH_NPM_REGISTRY" \
        --omit=dev --ignore-scripts --no-audit --no-fund \
    && chmod 0755 /app/open-terminal-entrypoint.sh \
    && chmod 0755 /opt/wangh/bundled-skills \
    && chmod -R go-w,a+rX /opt/wangh/bundled-skills

USER user
ENV HOME=/home/user \
    AGENT_WORKSPACE=/home/user/workspace \
    AGENT_BROWSER_EXECUTABLE_PATH=/usr/bin/chromium \
    OPEN_TERMINAL_FILE_BROWSER_ROOT=/home/user/workspace
WORKDIR /home/user/workspace
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD curl --silent --fail http://127.0.0.1:8000/health >/dev/null
ARG BUILD_HASH
ARG BUILD_VERSION=0.11.0
LABEL org.opencontainers.image.title="WanglabAI Executor" \
      org.opencontainers.image.description="Per-user OpenTerminal and WangH execution gateway" \
      org.opencontainers.image.version=${BUILD_VERSION} \
      org.opencontainers.image.revision=${BUILD_HASH}
ENTRYPOINT ["/usr/bin/tini", "--", "/app/executor-entrypoint.sh"]

FROM node:22-alpine3.20 AS web-build

WORKDIR /src
RUN apk add --no-cache git
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm CYPRESS_INSTALL_BINARY=0 npm ci --legacy-peer-deps
COPY src ./src
COPY static ./static
COPY scripts/browser-compat-entry.js scripts/build-browser-compat.mjs ./scripts/
COPY svelte.config.js vite.config.ts tsconfig.json tailwind.config.js postcss.config.js VERSION_NOTES.md ./
COPY wangh/dsh/packages/client/ui-primitives/src/ ./wangh/dsh/packages/client/ui-primitives/src/
COPY wangh/dsh/packages/client/ui-chat/src/client/chat/stat-dialog.module.css ./wangh/dsh/packages/client/ui-chat/src/client/chat/
ARG BUILD_HASH
ENV APP_BUILD_HASH=${BUILD_HASH}
RUN test -n "$BUILD_HASH" && test "$BUILD_HASH" != dev-build && npm run build

FROM node:22-alpine3.20 AS agent-worker-build

WORKDIR /src/agent-runtime
COPY agent-runtime/package.json agent-runtime/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --omit=dev --ignore-scripts
COPY agent-runtime/src ./src

FROM python:3.12-slim-bookworm AS wanglab

USER root
WORKDIR /app/backend
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=tesseract-build /opt/wangh/tesseract/ /opt/wangh/tesseract/
ARG TESSERACT_DEBIAN_MIRROR
RUN sed -i "s|http://deb.debian.org|${TESSERACT_DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        curl \
        ffmpeg \
        libmariadb-dev \
        libpq-dev \
        libsm6 \
        libstdc++6 \
        libxext6 \
        poppler-utils \
        tesseract-ocr \
        tesseract-ocr-chi-sim \
        tesseract-ocr-chi-tra \
        tini \
        util-linux \
        xfsprogs \
        zstd \
    && ln -sf /opt/wangh/tesseract/bin/tesseract /usr/local/bin/tesseract \
    && tesseract --version \
    && groupadd --gid 1000 user \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/bash user \
    && find /var/lib/apt/lists -mindepth 1 -delete

COPY backend/requirements.txt /tmp/wanglab-requirements.txt
ARG PIP_INDEX_URL
RUN --mount=type=bind,from=pdf-ocr-build,source=/opt/wangh/ocr-wheels,target=/opt/wangh/ocr-wheels \
    python3 -m pip install --no-cache-dir --upgrade pip \
    && python3 -m pip install --no-cache-dir /opt/wangh/ocr-wheels/*.whl -r /tmp/wanglab-requirements.txt \
    && rm -f /tmp/wanglab-requirements.txt

COPY wangh/terminals/pyproject.toml wangh/terminals/README.md /opt/terminals/
COPY wangh/terminals/terminals /opt/terminals/terminals
COPY wangh/runtime/terminals_backend.py /opt/terminals/terminals/backends/docker.py
COPY wangh/runtime/terminals_proxy.py /opt/terminals/terminals/routers/proxy.py
RUN python3 -m pip install --no-cache-dir /opt/terminals \
    && rm -r /opt/terminals \
    && mkdir -p /app/data /app/backend/data

COPY --from=web-immutable / /app/build/_app/immutable/
COPY --from=web-build /src/build /app/build
COPY wangh/dsh/packages/client/ui-primitives/MESSAGE_COPY_LICENSE.md /usr/local/share/licenses/dsh-message-copy-enhance/LICENSE
COPY wangh/dsh/packages/client/ui-primitives/src/SIDEBAR_LICENSE.md /usr/local/share/licenses/dsh-sidebar/LICENSE
COPY --from=web-build /src/VERSION_NOTES.md /app/VERSION_NOTES.md
COPY --from=web-build /src/package.json /app/package.json
COPY --from=agent-worker-build /src/agent-runtime /app/agent-runtime
COPY backend /app/backend
COPY --from=web-build /src/backend/open_webui/static/loader.js /app/backend/open_webui/static/loader.js
# Retain resident browsers' assets through the same authenticated BFF as runtime overlays.
COPY --chown=root:root --from=dsh-static-archive / /opt/wangh/dsh-static-archive/
RUN python3 -c 'from open_webui.utils.dsh_static_archive import verify_archive; print("Verified DSH legacy static URLs:", verify_archive("/opt/wangh/dsh-static-archive"))'
COPY wangh/runtime/unified-entrypoint.sh /app/unified-entrypoint.sh
COPY wangh/runtime/ensure-provider-config.py /app/ensure-provider-config.py
COPY wangh/runtime/healthcheck.sh /app/healthcheck.sh
COPY wangh/runtime/library-tex/broker.py /usr/local/libexec/wanglab-library-tex-broker.py
RUN chmod 0755 /app/unified-entrypoint.sh /app/ensure-provider-config.py /app/healthcheck.sh \
    && chmod -R a+rX /app/backend /app/build /app/agent-runtime \
    && chown -R user:user /app/backend /app/build /app/agent-runtime /app/VERSION_NOTES.md /app/package.json

ARG BUILD_HASH
ARG BUILD_VERSION=0.11.0
ENV PYTHONPATH=/app/backend \
    HOME=/home/user \
    PORT=8080 \
    HOST=0.0.0.0 \
    WANGLAB_ROLE=webui \
    TERMINALS_DATABASE_URL=sqlite+aiosqlite:////app/data/terminals.db \
    BUILD_HASH=${BUILD_HASH} \
    WEBUI_BUILD_HASH=${BUILD_HASH} \
    AGENT_HARNESS_GATEWAY_URL=http://webui:8080
EXPOSE 3000 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD ["/app/healthcheck.sh"]
COPY --from=node-runtime /usr/local/LICENSE /usr/local/share/licenses/node/LICENSE
LABEL org.opencontainers.image.title="WanglabAI" \
      org.opencontainers.image.description="WanglabAI WebUI and Terminals control plane" \
      org.opencontainers.image.source="https://github.com/ArtisanMinds/WanglabAI" \
      org.opencontainers.image.url="https://github.com/ArtisanMinds/WanglabAI" \
      org.opencontainers.image.version=${BUILD_VERSION} \
      org.opencontainers.image.revision=${BUILD_HASH}
ENTRYPOINT ["/usr/bin/tini", "--", "/app/unified-entrypoint.sh"]
