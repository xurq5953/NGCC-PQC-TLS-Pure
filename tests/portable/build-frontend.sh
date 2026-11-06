#!/usr/bin/env bash
set -Eeuo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
stage="$(mktemp -d /tmp/ngcc-portable-web.XXXXXX)"
export PATH="$root/.runtime/tools/node-v24.16.0-linux-x64/bin:$root/.runtime/tools:$PATH"
rsync -a --exclude=node_modules --exclude=dist --exclude=.pqc-tooling "$root/web/" "$stage/web/"
ln -s /home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/framework/p08-stage/project/web/node_modules "$stage/web/node_modules"
cp -a "$root/applications" "$stage/applications"
cd "$stage/web"
VITE_SERVICE_BASE_URL=/api/v1 VITE_PQC_PAYMENT_ENABLED=true VITE_PQC_LEGACY_HISTORY_ENABLED=false pnpm --config.verifyDepsBeforeRun=false run build
printf '%s\n' "$stage/web/dist" > "$root/.runtime/portable/frontend-stage"
echo "Portable frontend built: $stage/web/dist"
