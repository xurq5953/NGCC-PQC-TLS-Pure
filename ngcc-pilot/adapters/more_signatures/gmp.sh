#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/gmp-download build/gmp-source build/gmp-build build/gmp-install
base="$(pwd)/build"
archive="$base/gmp-download/gmp-6.2.1.tar.xz"
if [[ ! -f "$archive" ]]; then
    curl --fail --location --retry 3 --connect-timeout 20 --max-time 180 https://ftp.gnu.org/gnu/gmp/gmp-6.2.1.tar.xz -o "$archive"
fi
[[ "$(sha256sum "$archive" | cut -d ' ' -f 1)" == fd4829912cddd12f84181c3451cc752be224643e87fac497b69edddadc49b4f2 ]] || { echo 'GMP source SHA256 mismatch' >&2; exit 1; }
tar -xJf "$archive" --strip-components=1 -C "$base/gmp-source"
cd "$base/gmp-build"
if [[ ! -f Makefile ]]; then
    flags='-O2 -march=x86-64 -mno-avx -mno-avx2 -mno-aes -mno-pclmul -fno-tree-vectorize -fno-tree-slp-vectorize'
    if [[ $(uname -s) == Darwin ]]; then
        [[ $(uname -m) == arm64 ]] || { echo 'Use a native ARM64 terminal, without Rosetta' >&2; exit 1; }
        flags='-O2 -arch arm64 -fno-vectorize -fno-slp-vectorize'
    fi
    CFLAGS="$flags" "$base/gmp-source/configure" --disable-assembly --disable-shared --enable-static --with-pic --prefix="$base/gmp-install" > "$base/gmp-configure.log" 2>&1
fi
make -j4 > "$base/gmp-build.log" 2>&1
make install > "$base/gmp-install.log" 2>&1
echo "$base/gmp-install"
