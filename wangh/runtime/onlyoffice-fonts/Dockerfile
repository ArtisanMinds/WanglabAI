# syntax=docker/dockerfile:1
FROM onlyoffice/documentserver:9.2.1@sha256:fd38f611f1127190be306fa1eb09d5f4ff7d1d2509aef3dd14aa56377915829d AS office-runtime-source

# Keep the vendor's fonts (including Times New Roman and Asana Math). Add
# distribution-licensed CJK fonts; no Windows/Office font downloads.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-cjk=1:20230817+repack1-3 fonts-ebgaramond=0.016+git20210310.42d4f9f2-1 \
    && mkdir -p /tmp/office-font-package /usr/share/fonts/opentype/wanglab-office /usr/local/share/licenses/office-fonts/fandol \
    && cd /tmp/office-font-package \
    && apt-get download texlive-lang-chinese=2023.20240207-1 \
    && dpkg-deb -x texlive-lang-chinese_*.deb extracted \
    && cp extracted/usr/share/texlive/texmf-dist/fonts/opentype/public/fandol/FandolFang-Regular.otf /usr/share/fonts/opentype/wanglab-office/ \
    && cp extracted/usr/share/texlive/texmf-dist/fonts/opentype/public/fandol/FandolHei-Regular.otf extracted/usr/share/texlive/texmf-dist/fonts/opentype/public/fandol/FandolHei-Bold.otf extracted/usr/share/texlive/texmf-dist/fonts/opentype/public/fandol/FandolKai-Regular.otf /usr/share/fonts/opentype/wanglab-office/ \
    && cp extracted/usr/share/doc/texlive-doc/fonts/fandol/README extracted/usr/share/doc/texlive-doc/fonts/fandol/COPYING.gz /usr/local/share/licenses/office-fonts/fandol/ \
    && cp /usr/share/doc/fonts-noto-cjk/copyright /usr/local/share/licenses/office-fonts/noto-cjk-copyright \
    && cp /usr/share/doc/fonts-ebgaramond/copyright /usr/local/share/licenses/office-fonts/eb-garamond-copyright \
    && rm -rf /tmp/office-font-package /var/lib/apt/lists/*

COPY font-aliases.py /usr/local/lib/onlyoffice/font-aliases.py
COPY font-picker.js font-picker.py font-prune.py spellcheck.py /usr/local/lib/onlyoffice/
COPY 64-wanglab-office.conf /etc/fonts/conf.d/64-wanglab-office.conf

# Use the vendor's generator at build and startup, inserting aliases before
# its JS cache step. Both native PDF conversion and browser WASM read the
# same generated font selection records. Fail on an upstream script change.
RUN python3 - <<'PY'
from pathlib import Path
path = Path('/usr/bin/documentserver-generate-allfonts.sh')
source = path.read_text()
marker = 'echo -n Generating js caches, please wait...'
assert source.count(marker) == 1, 'Review the new ONLYOFFICE font generator before upgrading'
path.write_text(source.replace(marker, 'python3 /usr/local/lib/onlyoffice/font-aliases.py || exit 1\n\n' + marker))
# The vendor starts by flushing again with a minute-resolution timestamp.
# Derive its default from the actual catalog and SDK so rapid replacements
# cannot reuse an old font-numbering prefix. Explicit --hash still wins.
path = Path('/usr/bin/documentserver-flush-cache.sh')
source = path.read_text()
marker = "HASH=${HASH:-$(date +'%Y.%m.%d-%H%M' | openssl md5 | awk '{print $2}')}"
assert source.count(marker) == 1, 'Review the new ONLYOFFICE cache generator before upgrading'
files = ' '.join('/var/www/onlyoffice/documentserver/' + name for name in [
    'server/FileConverter/bin/font_selection.bin',
    'web-apps/apps/documenteditor/main/app.js',
    'sdkjs/word/sdk-all.js', 'sdkjs/slide/sdk-all.js', 'sdkjs/cell/sdk-all.js',
])
source = source.replace(marker, 'HASH=${HASH:-$(sha256sum ' + files + ' | sha256sum | cut -c 1-32)}')
path.write_text(source)
PY
RUN python3 /usr/local/lib/onlyoffice/font-prune.py --apply \
    && python3 /usr/local/lib/onlyoffice/font-picker.py \
    && python3 /usr/local/lib/onlyoffice/spellcheck.py \
    && fc-cache -f && documentserver-generate-allfonts.sh true \
    && python3 /usr/local/lib/onlyoffice/font-prune.py --record-generated \
    && documentserver-flush-cache.sh --hash "$(sha256sum /var/www/onlyoffice/documentserver/server/FileConverter/bin/font_selection.bin /var/www/onlyoffice/documentserver/web-apps/apps/documenteditor/main/app.js /var/www/onlyoffice/documentserver/sdkjs/word/sdk-all.js /var/www/onlyoffice/documentserver/sdkjs/slide/sdk-all.js /var/www/onlyoffice/documentserver/sdkjs/cell/sdk-all.js | sha256sum | cut -c 1-32)" --restart false

# Adapt the native desktop entry pages used by the workspace Files tab.
RUN python3 - <<'PYUI'
import gzip
from pathlib import Path

root = Path('/var/www/onlyoffice/documentserver')
entries = []
for editor, sdk in (('documenteditor', 'word'), ('presentationeditor', 'slide')):
    directory = root / 'web-apps/apps' / editor / 'main'
    for name in ('index.html', 'index_loader.html'):
        path = directory / name
        html = path.read_text()
        assets = ('app.js', f'../../../../sdkjs/{sdk}/sdk-all-min.js', f'../../../../sdkjs/{sdk}/sdk-all.js')
        assert html.count('<head>') == 1 and all((directory / asset).is_file() for asset in assets)
        # RequireJS still owns execution. Start the same downloads during HTML parsing.
        head = '\n'.join(f'<link rel="preload" as="script" href="{asset}">' for asset in assets)
        head += '\n<style>#header-logo,.brand-logo,#left-btn-about,#about-menu-panel{display:none!important}</style>'
        updated = html.replace('<head>', '<head>\n' + head, 1)
        path.write_text(updated)
        path.with_suffix('.html.gz').write_bytes(gzip.compress(updated.encode(), mtime=0))
        entries.append(str(path))
# The standard DocEditor.warmUp page preloads every editor. Files opens only
# Word and PowerPoint here (spreadsheets use Univer), so keep those two.
path = root / 'web-apps/apps/api/documents/preload.html'
lines = path.read_text().splitlines(keepends=True)
unused = ('/sdkjs/cell/', '/sdkjs/visio/', '/apps/spreadsheeteditor/', '/apps/visioeditor/')
counts = [sum(marker in line for line in lines) for marker in unused]
assert counts == [3, 2, 2, 2], 'Review the new ONLYOFFICE preload page before upgrading'
kept = [line for line in lines if not any(marker in line for marker in unused)]
updated = ''.join(kept)
assert all(f'/sdkjs/{sdk}/sdk-all.js' in updated for sdk in ('word', 'slide'))
assert all(f'/apps/{editor}/main/app.js' in updated for editor in ('documenteditor', 'presentationeditor'))
path.write_text(updated)
path.with_suffix('.html.gz').write_bytes(gzip.compress(updated.encode(), mtime=0))
entries.append(str(path))
flush = Path('/usr/bin/documentserver-flush-cache.sh')
source = flush.read_text()
marker = 'sdkjs/cell/sdk-all.js | sha256sum'
assert source.count(marker) == 1
flush.write_text(source.replace(marker, 'sdkjs/cell/sdk-all.js ' + ' '.join(entries) + ' | sha256sum'))
PYUI
RUN documentserver-flush-cache.sh --restart false

RUN apt-get -o Dir::Etc::sourcelist=sources.list.d/ubuntu.sources -o Dir::Etc::sourceparts=- update \
    && apt-get install -y --no-install-recommends brotli libnginx-mod-http-brotli-static \
    && rm -rf /var/lib/apt/lists/*

# Precompress the editor assets served by the vendor's static locations.
RUN <<'BROTLI'
set -eu
cd /var/www/onlyoffice/documentserver
find web-apps/apps/documenteditor/main web-apps/apps/presentationeditor/main web-apps/vendor \
    -type f \( -name '*.js' -o -name '*.css' -o -name '*.json' -o -name '*.html' -o -name '*.svg' \) \
    -size +16k -print0 | xargs -0 -r -n 1 -P 4 brotli -q 9 -k
brotli -q 9 -k sdkjs/word/sdk-all*.js sdkjs/slide/sdk-all*.js \
    sdkjs/common/libfont/engine/fonts.wasm sdkjs/common/Charts/ChartStyles.js
cache=/usr/local/share/office-fonts/brotli
mkdir -p "$cache"
find fonts -type f ! -name '*.*' -print0 | xargs -0 -r -P 4 -I '{}' sh -ec '
    name=$(sha256sum "$1" | cut -d" " -f1)
    brotli -q 9 -k -o "$2/$name.br" "$1"
    ln -s "$2/$name.br" "$1.br"
' sh '{}' "$cache"
BROTLI

RUN python3 - <<'PY'
from pathlib import Path

config = Path('/etc/onlyoffice/documentserver/nginx/includes/ds-docservice.conf')
source = config.read_text()
marker = 'gzip_static on;'
assert marker in source
config.write_text(source.replace(marker, marker + '\n  brotli_static on;'))

# allfontsgen can assign a different number after installing custom fonts.
# Publish the prebuilt encoding only for the bytes at the regenerated number.
generator = Path('/usr/bin/documentserver-generate-allfonts.sh')
source = generator.read_text()
before = '"$DIR/server/tools/allfontsgen"'
after = 'echo -n Generating presentation themes, please wait...'
assert source.count(before) == source.count(after) == 1
source = source.replace(before, 'find "$DIR/fonts" -maxdepth 1 -name "*.br" -type l -delete\n' + before)
source = source.replace(after, '''for font in "$DIR"/fonts/[0-9]*; do
    case "${font##*/}" in *.*) continue ;; esac
    [ -f "$font" ] || continue
    name=$(sha256sum "$font" | cut -d" " -f1)
    encoded="/usr/local/share/office-fonts/brotli/$name.br"
    [ ! -f "$encoded" ] || ln -s "$encoded" "$font.br"
done
''' + after)
generator.write_text(source)
PY

# Reuse the repository's Dockerfile.runtime rootfs-copy pattern: deletion in
# an overlay alone leaves the vendor's removed font bytes in lower layers.
# Preserve the pinned vendor's complete runtime ENV, volumes, ports and entry.
FROM scratch
COPY --from=office-runtime-source / /
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    OC_RELEASE_NUM=23 OC_RU_VER=7 OC_RU_REVISION_VER=0 OC_RESERVED_NUM=25 \
    OC_RU_DATE=01 OC_PATH=2370000 OC_FILE_SUFFIX=23.7.0.25.01 OC_VER_DIR=23_7 \
    OC_DOWNLOAD_URL=https://download.oracle.com/otn_software/linux/instantclient/2370000 \
    LANG=en_US.UTF-8 LANGUAGE=en_US:en LC_ALL=en_US.UTF-8 \
    DEBIAN_FRONTEND=noninteractive PG_VERSION=16 BASE_VERSION=24.04 \
    COMPANY_NAME=onlyoffice PRODUCT_NAME=documentserver PRODUCT_EDITION="" \
    DS_PLUGIN_INSTALLATION=false DS_DOCKER_INSTALLATION=true ACCEPT_EULA=Y
LABEL maintainer="Ascensio System SIA <support@onlyoffice.com>" \
    org.opencontainers.image.ref.name=ubuntu \
    org.opencontainers.image.version=24.04
EXPOSE 80 443
VOLUME ["/var/log/onlyoffice", "/var/lib/onlyoffice", "/var/www/onlyoffice/Data", "/var/lib/postgresql", "/var/lib/rabbitmq", "/var/lib/redis", "/usr/share/fonts/truetype/custom"]
ENTRYPOINT ["/app/ds/run-document-server.sh"]
