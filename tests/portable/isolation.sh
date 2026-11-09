#!/usr/bin/env bash
# Optional Linux integration test when Docker is unavailable. Requires root,
# mount/PID/network namespaces and an existing read-only Python/Redis toolchain.
# All application files and data are private copies; never runs in host namespaces.
set -Eeuo pipefail
[[ ( $# == 1 || $# == 2 ) && $(id -u) == 0 ]] || { echo 'Run as root in Linux with a verified context directory argument and optional previous test stage.' >&2; exit 2; }
readonly app=/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS
readonly data=/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c
readonly cache=/home/xurq/.cache/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c
stage="${2:-}"
if [[ -n "$stage" ]]; then
    [[ "$stage" == /tmp/ngcc-portable-isolated.* && "$(readlink -f "$stage")" == "$stage" && -d "$stage/app" ]] || exit 2
else
    stage="$(mktemp -d /tmp/ngcc-portable-isolated.XXXXXX)"
fi
chmod 0755 "$stage"
mkdir -p "$stage/app" "$stage/data" "$stage/framework" "$stage/helper" "$stage/native-cache"
if [[ $# == 1 ]]; then cp -a "$1/app/." "$stage/app/"; fi
if [[ $# == 1 ]]; then cp -a "$1/development-sources" "$stage/app/development-sources"; fi
# Include the current deployment implementation during local development.
cp -a "$app/deploy/portable/." "$stage/app/deploy/portable/"
[[ -f "$app/.runtime/portable/frontend-stage" ]] || { echo 'Run tests/portable/build-frontend.sh first.' >&2; exit 2; }
if [[ ! -d "$stage/app/web/dist" ]]; then cp -a "$(cat "$app/.runtime/portable/frontend-stage")" "$stage/app/web/dist"; fi
cp "$1/manifest.json" "$stage/app/portable-manifest.json"
cp "$app/.runtime/tools/uv" "$stage/uv"
chown -R 1000:1000 "$stage/app" "$stage/data"
printf '%s\n' "$stage" > "$app/.runtime/portable/isolation-stage"
export NGCC_ISOLATED_STAGE="$stage" NGCC_ISOLATED_CONTEXT="$1"
exec unshare --mount --net --pid --fork --mount-proc /bin/bash "$app/tests/portable/isolation-child.sh"
