# syntax=docker/dockerfile:1
FROM ghcr.io/lcpu-club/sharelatex-base:2024.1@sha256:cec30344f9b113c9bbddf11ad22e9d1f4a3f8aedd9dc9cdd72bb433094a03905 AS texlive

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 perl fontconfig fonts-noto-cjk libfontconfig1 libfreetype6 libx11-6 libxext6 ghostscript \
    && rm -rf /var/lib/apt/lists/*
COPY --from=texlive /usr/local/texlive/2024 /usr/local/texlive/2024
ENV PATH="/usr/local/texlive/2024/bin/x86_64-linux:${PATH}"
COPY texmf/ /usr/local/texlive/texmf-local/
RUN mktexlsr && ln -s /usr/local/texlive/2024/texmf-var/fonts/conf/texlive-fontconfig.conf /etc/fonts/conf.d/09-texlive.conf \
    && fc-cache -f && xelatex --version && latexmk -v
COPY run.py /opt/library-tex/
USER 65534:65534
ENV HOME=/tmp
WORKDIR /tmp
ENTRYPOINT ["python3", "/opt/library-tex/run.py"]
