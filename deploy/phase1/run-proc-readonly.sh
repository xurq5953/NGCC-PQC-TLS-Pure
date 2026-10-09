#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
[[ $# -eq 1 && "$1" =~ ^[0-9]+$ && "$(id -u)" == 0 ]] || exit 2
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"
DATA_ROOT="$(jq -er '.runtime_data_root' "$REPO_ROOT/.plan/environment.lock.json")"
[[ "$DATA_ROOT" == /home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c ]]
[[ "$(jq -er '.runtime_repo_root' "$REPO_ROOT/.plan/environment.lock.json")" == "$REPO_ROOT" ]]
UV_BIN="$REPO_ROOT/.runtime/tools/uv"
[[ "$(sha256sum "$UV_BIN" | awk '{print $1}')" == "$(jq -er '.installed_tool_sha256[".runtime/tools/uv"]' "$REPO_ROOT/.plan/environment.lock.json")" ]]
export UV_NO_SYNC=1 UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT="$DATA_ROOT/framework/venv"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
cd -- "$REPO_ROOT"
exec "$UV_BIN" --no-cache run --project "$DATA_ROOT/framework/project" --no-sync --offline --python "$DATA_ROOT/framework/venv/bin/python" python -I -S -B deploy/phase1/proc_inspection.py "$1"
