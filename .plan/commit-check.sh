#!/usr/bin/env bash
# Run the repository's required pre-commit gate in its prepared WSL toolchain.
set -Eeuo pipefail
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd -- "$REPO_ROOT"
TASK_DATA="$(jq -er '.runtime_data_root' .plan/environment.lock.json)"
[[ "$REPO_ROOT" == "$(jq -er '.runtime_repo_root' .plan/repo_binding.local.json)" ]]
export PATH="$REPO_ROOT/.runtime/tools:$REPO_ROOT/.runtime/tools/node-v24.16.0-linux-x64/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$TASK_DATA/framework/venv"
export UV_PYTHON="$TASK_DATA/framework/venv/bin/python"
export UV_NO_SYNC=1 UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never PYTHONDONTWRITEBYTECODE=1
TARGET="${1:-all}"
case "$TARGET" in all|backend|frontend) ;; *) exit 2 ;; esac
exec "$REPO_ROOT/.runtime/tools/just" --justfile "$REPO_ROOT/justfile" check "$TARGET"
