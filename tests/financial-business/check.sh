#!/usr/bin/env bash
set -Eeuo pipefail
task_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
export PATH="$task_root/.runtime/tools/node-v24.16.0-linux-x64/bin:$task_root/.runtime/tools:$PATH"
task_stage="$(mktemp -d /tmp/ngcc-financial-check.XXXXXX)"
task_dependencies="$(jq -er .runtime_data_root "$task_root/.plan/repo_binding.local.json")/framework/p08-stage/project/web/node_modules"
mkdir -p "$task_stage/web"
rsync -a --exclude=node_modules --exclude=dist --exclude=.pqc-tooling --exclude=.git "$task_root/web/" "$task_stage/web/"
ln -s "$task_dependencies" "$task_stage/web/node_modules"
mkdir -p "$task_stage/bin"
printf '#!/usr/bin/env bash\nexec "%s" --config.verifyDepsBeforeRun=false "$@"\n' "$task_root/.runtime/tools/pnpm" > "$task_stage/bin/pnpm"
chmod +x "$task_stage/bin/pnpm"
export PATH="$task_stage/bin:$PATH"
cp "$task_root/justfile" "$task_stage/justfile"
cp -r "$task_root/applications" "$task_stage/applications"
echo "Isolated frontend check: $task_stage"
cd "$task_stage"
just check frontend
