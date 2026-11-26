# syntax=docker/dockerfile:1
FROM ghcr.io/lcpu-club/sharelatex-base:2025.1@sha256:d3e48ea32f97495e4b78ad5b7fb193049cd73ca5fb15053e5eee5ac53e324b97 AS texlive

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 perl fontconfig fonts-noto-cjk libfontconfig1 libfreetype6 libx11-6 libxext6 ghostscript \
    && rm -rf /var/lib/apt/lists/*
COPY --from=texlive /usr/local/texlive/2025 /usr/local/texlive/2025
ENV PATH="/usr/local/texlive/2025/bin/x86_64-linux:${PATH}"
COPY texmf/ /usr/local/texlive/texmf-local/
RUN mktexlsr && ln -s /usr/local/texlive/2025/texmf-var/fonts/conf/texlive-fontconfig.conf /etc/fonts/conf.d/09-texlive.conf \
    && fc-cache -f && xelatex --version && latexmk -v \
    && TERM=dumb TEXMFCACHE=/tmp/tex-font-index luaotfload-tool --update --quiet \
    && mkdir -p /opt/library-tex/luaotfload-names \
    && mv /tmp/tex-font-index/luatex-cache/generic/names/luaotfload-names.* /opt/library-tex/luaotfload-names/ \
    && rm -rf /tmp/tex-font-index
COPY run.py /opt/library-tex/
USER 65534:65534
ENV HOME=/tmp
WORKDIR /tmp
ENTRYPOINT ["python3", "/opt/library-tex/run.py"]
