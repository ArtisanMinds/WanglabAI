#!/bin/sh
set -eu

version=5.5.4
prefix=/opt/wangh/tesseract
source_dir=$(mktemp -d)
trap 'rm -rf "$source_dir"' EXIT
cd "$source_dir"

curl --fail --location --retry 3 --output tesseract.tar.gz \
    "https://codeload.github.com/tesseract-ocr/tesseract/tar.gz/refs/tags/$version"
printf '%s  %s\n' 'a8dbf8b8c8ee427ff6ad1d99116502feaf59440af1adb893caf60a6576826cf4' tesseract.tar.gz | sha256sum --check
tar -xf tesseract.tar.gz --strip-components=1

cmake -S . -B build -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_INSTALL_RPATH='$ORIGIN;$ORIGIN/../lib' \
    -DCMAKE_CXX_FLAGS='-DTESSDATA_PREFIX=\"/usr/share/tesseract-ocr/5\"' \
    -DBUILD_SHARED_LIBS=ON -DBUILD_TRAINING_TOOLS=OFF
cmake --build build --parallel "${TESSERACT_BUILD_JOBS:-12}"
cmake --install build --strip

# Debian 13 uses a different Leptonica SONAME. Ship the build's Debian 12 library.
cp -L "$(gcc -print-file-name=liblept.so.5)" "$prefix/lib/liblept.so.5"
install -Dm0644 LICENSE "$prefix/share/licenses/tesseract/LICENSE"
install -Dm0644 /usr/share/doc/liblept5/copyright "$prefix/share/licenses/leptonica/copyright"
test "$("$prefix/bin/tesseract" --version | head -1)" = "tesseract $version"
