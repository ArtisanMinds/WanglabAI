# syntax=docker/dockerfile:1

# Build WangH from the checked-out DSH source. The runtime image must not
# silently pull a different npm release than the source lock in this repo.
ARG OPEN_TERMINAL_IMAGE=wanglabai-open-terminal:dsh-source-candidate
FROM ${OPEN_TERMINAL_IMAGE} AS dsh-build

USER root

WORKDIR /opt/deepseek-harness

RUN node --version \
    && python3 --version \
    && make --version \
    && g++ --version \
    && git --version \
    && npm install --global pnpm@11.7.0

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
RUN pnpm --config.inject-workspace-packages=true \
    --config.dangerously-allow-all-builds=true \
    deploy --filter @deepseek-ai/dsh --prod /opt/dsh-runtime

FROM ${OPEN_TERMINAL_IMAGE}

USER root
WORKDIR /opt/wangh

RUN cp /app/entrypoint.sh /app/open-terminal-entrypoint.sh

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        poppler-utils \
        tesseract-ocr \
        tesseract-ocr-chi-sim \
        tesseract-ocr-chi-tra \
        tini \
    && rm -rf /var/lib/apt/lists/*

COPY --from=dsh-build /opt/dsh-runtime /opt/dsh-runtime
# pnpm deploy keeps `link:` vendored packages as links into the workspace.
# Keep those links valid in the slim runtime without shipping the full source
# checkout: these two libraries are imported by the host dependency graph.
COPY --from=dsh-build /opt/deepseek-harness/vendor/cosmokit /opt/deepseek-harness/vendor/cosmokit
COPY --from=dsh-build /opt/deepseek-harness/vendor/schemastery /opt/deepseek-harness/vendor/schemastery
RUN ln -s /opt/dsh-runtime/lib/bin.js /usr/local/bin/dsh \
    && chmod 0755 /opt/dsh-runtime/lib/bin.js

COPY wangh/runtime/gateway.py ./
COPY wangh/runtime/wanglab-search-provider.mjs ./
COPY wangh/runtime/wanglab.patch.yml ./wanglab.patch.yml
COPY wangh/runtime/entrypoint.sh /app/entrypoint.sh
COPY wangh/runtime/prepare-dsh-modules.sh /opt/wangh/prepare-dsh-modules.sh

RUN chmod 0755 /app/entrypoint.sh /app/open-terminal-entrypoint.sh /opt/wangh/prepare-dsh-modules.sh \
    # pnpm deploy preserves restrictive package-file modes.  The runtime user
    # must be able to read package.json so Node resolves workspace package
    # exports (otherwise it falls back to a non-existent index.js).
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
