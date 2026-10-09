#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

if [[ $# -ne 1 || ! "$1" =~ ^(P07-G0[1-7]|fault-bank-(start|restore|status)|unit|check|fmt)$ ]]; then
    printf 'usage: %s P07-G01..P07-G07|fault-bank-start|fault-bank-restore|fault-bank-status|unit|check|fmt\n' "$0" >&2
    exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"
BINDING="$REPO_ROOT/.plan/repo_binding.local.json"
LOCK="$REPO_ROOT/.plan/environment.lock.json"
[[ -f "$BINDING" && ! -L "$BINDING" && -f "$LOCK" && ! -L "$LOCK" ]] || {
    printf 'P07 runtime binding or environment lock is missing\n' >&2
    exit 2
}

RUNTIME_KIND="$(jq -er '.runtime_kind' "$BINDING")"
WSL_DISTRO="$(jq -er '.wsl_distro' "$BINDING")"
BOUND_REPO="$(jq -er '.runtime_repo_root' "$BINDING")"
RUNTIME_DATA_ROOT="$(jq -er '.runtime_data_root' "$BINDING")"
LOCK_REPO="$(jq -er '.runtime_repo_root' "$LOCK")"
LOCK_DATA_ROOT="$(jq -er '.runtime_data_root' "$LOCK")"
[[ "$RUNTIME_KIND" == wsl && "$BOUND_REPO" == "$REPO_ROOT" && "$LOCK_REPO" == "$REPO_ROOT" ]] || {
    printf 'P07 repository/runtime binding mismatch\n' >&2
    exit 2
}
[[ "$WSL_DISTRO" == Ubuntu-24.04 && "$RUNTIME_DATA_ROOT" == "$LOCK_DATA_ROOT" && "$RUNTIME_DATA_ROOT" == /* ]] || {
    printf 'P07 requires the frozen Ubuntu-24.04 Linux runtime root\n' >&2
    exit 2
}
case "$RUNTIME_DATA_ROOT" in /mnt/*) printf 'P07 runtime data must be on the Linux filesystem\n' >&2; exit 2 ;; esac
[[ -d "$RUNTIME_DATA_ROOT" && ! -L "$RUNTIME_DATA_ROOT" && "$(stat -c '%a' "$RUNTIME_DATA_ROOT")" == 700 ]] || {
    printf 'P07 runtime_data_root must exist, be non-symlinked, and retain mode 0700\n' >&2
    exit 2
}

PRIVATE_ROOT="$RUNTIME_DATA_ROOT/framework"
PRIVATE_PROJECT="$PRIVATE_ROOT/project"
PRIVATE_VENV="$PRIVATE_ROOT/venv"
PRIVATE_PYTHON="$PRIVATE_VENV/bin/python"
UV_BIN="$REPO_ROOT/.runtime/tools/uv"
JUST_BIN="$REPO_ROOT/.runtime/tools/just"
[[ -d "$PRIVATE_PROJECT" && ! -L "$PRIVATE_PROJECT" && -d "$PRIVATE_VENV" && ! -L "$PRIVATE_VENV" && -x "$PRIVATE_PYTHON" && -x "$UV_BIN" && -x "$JUST_BIN" ]] || {
    printf 'P07 frozen framework project/venv/uv/just is unavailable; gates will not install dependencies\n' >&2
    exit 2
}

verify_locked_tool() {
    local relative="$1"
    local executable="$2"
    local expected actual
    expected="$(jq -er --arg path "$relative" '.installed_tool_sha256[$path]' "$LOCK")"
    actual="$(sha256sum "$executable" | awk '{print $1}')"
    [[ "$actual" == "$expected" ]] || {
        printf 'P07 frozen tool hash mismatch: %s\n' "$relative" >&2
        exit 2
    }
}

verify_locked_tool '.runtime/tools/uv' "$UV_BIN"
verify_locked_tool '.runtime/tools/just' "$JUST_BIN"

export UV_PROJECT_ENVIRONMENT="$PRIVATE_VENV"
export UV_NO_SYNC=1
export UV_OFFLINE=1
export UV_PYTHON_DOWNLOADS=never
export UV_PYTHON_INSTALL_DIR="$PRIVATE_ROOT/python"
export UV_MANAGED_PYTHON=1
export UV_PYTHON="$PRIVATE_PYTHON"
export PYTHONDONTWRITEBYTECODE=1
export GIT_CONFIG_NOSYSTEM=1
export PYTHONNOUSERSITE=1
export PATH="$REPO_ROOT/.runtime/tools:/usr/local/bin:/usr/bin:/bin"
cd -- "$REPO_ROOT"
case "$1" in
    fmt)
        "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" \
            python -B -m ruff check --fix worker/pqc app/business/pqc/orchestration tests/runs
        module=ruff; arguments=(format worker/pqc app/business/pqc/orchestration tests/runs)
        ;;
    unit) module=pytest; arguments=(-q -p no:cacheprovider tests/runs) ;;
    check) module=ruff; arguments=(check worker/pqc app/business/pqc/orchestration tests/runs) ;;
    fault-bank-start) module=tests.runs.bank_fault_runtime; arguments=(start) ;;
    fault-bank-restore) module=tests.runs.bank_fault_runtime; arguments=(restore) ;;
    fault-bank-status) module=tests.runs.bank_fault_runtime; arguments=(status) ;;
    P07-G0[1-7]) module=tests.runs.gates; arguments=(--gate "$1") ;;
esac
exec "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" \
    python -B -m "$module" "${arguments[@]}"
