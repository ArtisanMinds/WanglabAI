#!/bin/sh
set -eu

source_dir=$(mktemp -d)
trap 'rm -rf "$source_dir"' EXIT
cd "$source_dir"

fetch_source() {
    if [ -f "/opt/wangh/ocr-sources/$1" ]; then
        cp "/opt/wangh/ocr-sources/$1" "$1"
    else
        curl -fsSL --retry 3 -o "$1" "$2"
    fi
}

fetch_source mupdf-1.28.6-source.tar.gz \
    https://github.com/ArtifexSoftware/mupdf-downloads/releases/download/1.28.6/mupdf-1.28.6-source.tar.gz
fetch_source pymupdf_lite-2.2.tar.gz \
    https://files.pythonhosted.org/packages/1b/ce/bd7ae61e8226400314d489804ab0e71854cd018ab0f7d24e5cb841ba1c52/pymupdf_lite-2.2.tar.gz
sha256sum --check <<'SHA256'
dc85000640a45d90ca9b77b061f6ca67cce0c4d4fbecf8819647baf573eef101  mupdf-1.28.6-source.tar.gz
57cd4615f5b8ff487f660066f24475dc595db41ce76aaae5130488276f342f65  pymupdf_lite-2.2.tar.gz
SHA256
tar -xf mupdf-1.28.6-source.tar.gz

export PYMUPDF_SETUP_MUPDF_BUILD="$source_dir/mupdf-1.28.6-source"
export PKG_CONFIG_PATH=/opt/wangh/tesseract/lib/pkgconfig
export LD_LIBRARY_PATH=/opt/wangh/tesseract/lib
export MUPDF_MAKE='make USE_SYSTEM_TESSERACT=yes USE_SYSTEM_LEPTONICA=yes XLIB_LDFLAGS=-Wl,-Bsymbolic,-rpath,/opt/wangh/tesseract/lib'
python3 -m pip wheel --no-cache-dir --no-deps --wheel-dir /opt/wangh/ocr-wheels ./pymupdf_lite-2.2.tar.gz
python3 -m pip download --no-cache-dir --no-deps --only-binary=:all: \
    --dest /opt/wangh/ocr-wheels pycrdt==0.14.13
