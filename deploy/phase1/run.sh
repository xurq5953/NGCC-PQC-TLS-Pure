#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
[[ $# -ge 1 ]] || exit 2
ACTION="$1"
case "$ACTION" in
    operate) [[ $# -eq 2 ]] && [[ "$2" == start || "$2" == restart || "$2" == stop || "$2" == status ]] || exit 2 ;;
    reset-demo) [[ $# -eq 2 && "$2" == --yes-test-data ]] || exit 2 ;;
    P10-G0[1-6]|fmt|rebuild-benchmark-assets|refresh-benchmark-assets|refresh-assets|startup-probe|unit|prepare-assets|prepare-package|provision-main|provision-clean|start-demo|stop-demo|health-check|status) [[ $# -eq 1 ]] || exit 2 ;;
    *) printf 'Unknown fixed P10 operation\n' >&2; exit 2 ;;
esac
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"
BINDING="$REPO_ROOT/.plan/repo_binding.local.json"
LOCK="$REPO_ROOT/.plan/environment.lock.json"
[[ -f "$BINDING" && ! -L "$BINDING" && -f "$LOCK" && ! -L "$LOCK" ]] || exit 2
BOUND_REPO="$(jq -er '.runtime_repo_root' "$BINDING")"
DATA_ROOT="$(jq -er '.runtime_data_root' "$BINDING")"
[[ "$BOUND_REPO" == "$REPO_ROOT" && "$(jq -er '.runtime_repo_root' "$LOCK")" == "$REPO_ROOT" ]] || exit 2
[[ "$(jq -er '.runtime_data_root' "$LOCK")" == "$DATA_ROOT" && "$(jq -er '.runtime_kind' "$LOCK")" == wsl && "$(jq -er '.wsl_distro' "$LOCK")" == Ubuntu-24.04 ]] || exit 2
case "$DATA_ROOT" in /mnt/*|'') exit 2 ;; esac
[[ -d "$DATA_ROOT" && ! -L "$DATA_ROOT" && "$(stat -c '%a' "$DATA_ROOT")" == 700 ]] || exit 2
PRIVATE_PROJECT="$DATA_ROOT/framework/project"
PRIVATE_VENV="$DATA_ROOT/framework/venv"
PRIVATE_PYTHON="$PRIVATE_VENV/bin/python"
UV_BIN="$REPO_ROOT/.runtime/tools/uv"
[[ -d "$PRIVATE_PROJECT" && -x "$PRIVATE_PYTHON" && -x "$UV_BIN" ]] || exit 2
for relative in .runtime/tools/uv .runtime/tools/just; do
    expected="$(jq -er --arg path "$relative" '.installed_tool_sha256[$path]' "$LOCK")"
    actual="$(sha256sum "$REPO_ROOT/$relative" | awk '{print $1}')"
    [[ "$actual" == "$expected" ]] || exit 2
done
export UV_PROJECT_ENVIRONMENT="$PRIVATE_VENV" UV_NO_SYNC=1 UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never
export UV_PYTHON_INSTALL_DIR="$DATA_ROOT/framework/python" UV_MANAGED_PYTHON=1 UV_PYTHON="$PRIVATE_PYTHON"
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 GIT_CONFIG_NOSYSTEM=1 PYTHONPATH="$REPO_ROOT"
export PATH="$REPO_ROOT/.runtime/tools:/usr/local/bin:/usr/bin:/bin"
cd -- "$REPO_ROOT"
case "$ACTION" in
    operate) module=deploy.phase1.operator; arguments=("$2") ;;
    unit) module=pytest; arguments=(-q -p no:cacheprovider tests/phase1/test_p10_startup.py) ;;
    startup-probe) module=tests.phase1.p10_startup_probe; arguments=() ;;
    fmt)
        "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" python -B -m ruff format deploy/phase1
        "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" python -B -m ruff check --fix deploy/phase1
        exec "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" python -B -m ruff format deploy/phase1
        ;;
    P10-G0[1-6]) module=deploy.phase1.gates; arguments=(--gate "$ACTION") ;;
    *) module=deploy.phase1.cli; arguments=("$@") ;;
esac
exec "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" python -B -m "$module" "${arguments[@]}"
