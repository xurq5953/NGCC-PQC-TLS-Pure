#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

if [[ $# -ne 1 || ! "$1" =~ ^(resume-checks|recheck|readers|browser-options|live-process|target-fault-start|abort-browser|process|live|target-backup|target-migrate|target-start|target-restart|target-progress|source-check|repair|frontend-format|sources|typecheck|format-sources|generate|contracts|unit|integration|e2e|all|migration|baseline|fmt|check|history)$ ]]; then
    printf 'usage: %s repair|frontend-format|sources|typecheck|format-sources|generate|contracts|unit|integration|e2e|all|migration|baseline|fmt|check|history\n' "$0" >&2
    exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"
BINDING="$REPO_ROOT/.plan/repo_binding.local.json"
LOCK="$REPO_ROOT/.plan/environment.lock.json"
[[ -f "$BINDING" && ! -L "$BINDING" && -f "$LOCK" && ! -L "$LOCK" ]] || {
    printf 'P06 runtime binding or environment lock is missing\n' >&2
    exit 2
}

RUNTIME_KIND="$(jq -er '.runtime_kind' "$BINDING")"
WSL_DISTRO="$(jq -er '.wsl_distro' "$BINDING")"
BOUND_REPO="$(jq -er '.runtime_repo_root' "$BINDING")"
RUNTIME_DATA_ROOT="$(jq -er '.runtime_data_root' "$BINDING")"
LOCK_REPO="$(jq -er '.runtime_repo_root' "$LOCK")"
LOCK_DATA_ROOT="$(jq -er '.runtime_data_root' "$LOCK")"
[[ "$RUNTIME_KIND" == wsl && "$BOUND_REPO" == "$REPO_ROOT" && "$LOCK_REPO" == "$REPO_ROOT" ]] || {
    printf 'P06 repository/runtime binding mismatch\n' >&2
    exit 2
}
[[ "$WSL_DISTRO" == Ubuntu-24.04 && "$RUNTIME_DATA_ROOT" == "$LOCK_DATA_ROOT" && "$RUNTIME_DATA_ROOT" == /* ]] || {
    printf 'P06 requires the frozen Ubuntu-24.04 Linux runtime root\n' >&2
    exit 2
}
case "$RUNTIME_DATA_ROOT" in /mnt/*) printf 'P06 runtime data must be on the Linux filesystem\n' >&2; exit 2 ;; esac
[[ -d "$RUNTIME_DATA_ROOT" && ! -L "$RUNTIME_DATA_ROOT" && "$(stat -c '%a' "$RUNTIME_DATA_ROOT")" == 700 ]] || {
    printf 'P06 runtime_data_root must exist, be non-symlinked, and retain mode 0700\n' >&2
    exit 2
}

PRIVATE_ROOT="$RUNTIME_DATA_ROOT/framework"
PRIVATE_PROJECT="$PRIVATE_ROOT/project"
PRIVATE_VENV="$PRIVATE_ROOT/venv"
PRIVATE_PYTHON="$PRIVATE_VENV/bin/python"
UV_BIN="$REPO_ROOT/.runtime/tools/uv"
[[ -d "$PRIVATE_PROJECT" && ! -L "$PRIVATE_PROJECT" && -x "$PRIVATE_PYTHON" && -x "$UV_BIN" ]] || {
    printf 'P06 frozen private framework project/venv/uv is unavailable; tests will not install dependencies\n' >&2
    exit 2
}

export UV_PROJECT_ENVIRONMENT="$PRIVATE_VENV"
export UV_NO_SYNC=1
export UV_OFFLINE=1
export UV_PYTHON_DOWNLOADS=never
export UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python"
export UV_MANAGED_PYTHON=1
export UV_PYTHON="$PRIVATE_PYTHON"
export PYTHONDONTWRITEBYTECODE=1
export GIT_CONFIG_NOSYSTEM=1
export PATH="$PRIVATE_VENV/bin:$REPO_ROOT/.runtime/tools:$REPO_ROOT/.runtime/tools/node-v24.16.0-linux-x64/bin:/usr/local/bin:/usr/bin:/bin"
cd -- "$REPO_ROOT"
exec "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" \
    python -B -m tests.experiments.gates "$1"
