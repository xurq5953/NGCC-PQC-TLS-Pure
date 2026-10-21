#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
DATA_ROOT="$(jq -er '.runtime_data_root' "$REPO_ROOT/.plan/repo_binding.local.json")"
[[ "$DATA_ROOT" == /home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c && "$(uname -r)" == 5.15.167.4-microsoft-standard-WSL2 && "$(id -u)" == 1000 ]] || exit 2
BUILD_ROOT="$DATA_ROOT/benchmark/network-build"
SOURCE_ID=6ac7abbd97a07d5b0bc4bbdb0f3b364f8eb2a22b
mkdir -p -- "$BUILD_ROOT"
chmod 700 -- "$BUILD_ROOT"
[[ ! -L "$BUILD_ROOT" && "$(realpath "$BUILD_ROOT")" == "$BUILD_ROOT" ]] || exit 2
ARCHIVE="$BUILD_ROOT/linux-$SOURCE_ID.tar.gz"
if [[ ! -f "$ARCHIVE" ]]; then
    curl --fail --location --proto '=https' --tlsv1.2 --max-redirs 3 --connect-timeout 15 --max-time 600 --output "$ARCHIVE.part" "https://codeload.github.com/microsoft/WSL2-Linux-Kernel/tar.gz/$SOURCE_ID"
    mv -- "$ARCHIVE.part" "$ARCHIVE"
fi
SOURCE="$BUILD_ROOT/source-$SOURCE_ID"
if [[ ! -d "$SOURCE" ]]; then
    mkdir -- "$SOURCE"
    tar --extract --gzip --file "$ARCHIVE" --strip-components=1 --no-same-owner --directory "$SOURCE"
fi
OBJECTS="$BUILD_ROOT/objects-$SOURCE_ID"
mkdir -p -- "$OBJECTS"
if [[ ! -f "$OBJECTS/.config" ]]; then
    zcat /proc/config.gz > "$OBJECTS/.config"
    "$SOURCE/scripts/config" --file "$OBJECTS/.config" --module NET_SCH_NETEM
fi
make -s -C "$SOURCE" O="$OBJECTS" CC=gcc-11 LOCALVERSION= olddefconfig
[[ "$(make -s -C "$SOURCE" O="$OBJECTS" LOCALVERSION= kernelrelease)" == "$(uname -r)" ]] || { printf 'Kernel release differs; refusing module preparation\n' >&2; exit 2; }
printf 'Preparing matching netem module; private build.log records compiler output.\n'
make -j8 -C "$SOURCE" O="$OBJECTS" CC=gcc-11 LOCALVERSION= vmlinux modules > "$BUILD_ROOT/build.log" 2>&1
MODULE="$OBJECTS/net/sched/sch_netem.ko"
[[ -f "$MODULE" ]] || exit 2
# Split BTF must reference the running kernel, not a locally rebuilt type table.
objcopy --remove-section .BTF --remove-section .BTF.ext "$MODULE"
pahole -J --skip_encoding_btf_enum64 --btf_base /sys/kernel/btf/vmlinux "$MODULE"
modinfo "$MODULE" | sed -n '/^name:/p;/^vermagic:/p;/^depends:/p'
sha256sum "$MODULE" > "$BUILD_ROOT/sch_netem.sha256"
printf 'Prepared module only: %s\n' "$MODULE"
