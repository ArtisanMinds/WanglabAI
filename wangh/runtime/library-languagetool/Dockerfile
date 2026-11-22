# syntax=docker/dockerfile:1
FROM debian:bookworm-slim AS distribution
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fLsS --retry 3 --connect-timeout 20 --max-time 600 \
      https://languagetool.org/download/LanguageTool-6.6.zip -o /tmp/languagetool.zip \
    && echo '53600506b399bb5ffe1e4c8dec794fd378212f14aaf38ccef9b6f89314d11631  /tmp/languagetool.zip' | sha256sum -c - \
    && unzip -q /tmp/languagetool.zip -d /opt

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless python3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=distribution /opt/LanguageTool-6.6 /opt/languagetool
COPY yalafi/ /opt/library-languagetool/yalafi/
COPY yalafi/LICENSE /usr/share/doc/yalafi/LICENSE
COPY server.py tex_prose.py languagetool.properties /opt/library-languagetool/
COPY --chmod=0755 entrypoint.sh /opt/library-languagetool/entrypoint.sh
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 65534:65534
WORKDIR /opt/library-languagetool
ENTRYPOINT ["/opt/library-languagetool/entrypoint.sh"]
