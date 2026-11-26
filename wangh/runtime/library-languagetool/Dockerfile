# syntax=docker/dockerfile:1
FROM debian:bookworm-slim AS distribution
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates maven \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY pom.xml maven-settings.xml ./
RUN --mount=type=cache,target=/root/.m2/repository,sharing=locked \
    mvn --settings maven-settings.xml --batch-mode --strict-checksums --no-transfer-progress \
    org.apache.maven.plugins:maven-dependency-plugin:3.8.1:copy-dependencies \
    -DincludeScope=runtime -DoutputDirectory=/opt/languagetool

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless python3 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=distribution /opt/languagetool /opt/languagetool
COPY yalafi/ /opt/library-languagetool/yalafi/
COPY yalafi/LICENSE /usr/share/doc/yalafi/LICENSE
COPY server.py tex_prose.py languagetool.properties /opt/library-languagetool/
COPY --chmod=0755 entrypoint.sh /opt/library-languagetool/entrypoint.sh
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 65534:65534
WORKDIR /opt/library-languagetool
ENTRYPOINT ["/opt/library-languagetool/entrypoint.sh"]
