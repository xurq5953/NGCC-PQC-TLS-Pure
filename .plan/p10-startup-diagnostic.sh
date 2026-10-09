#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
case "${1:-}" in
    experiment-quality) SCRIPT=.plan/experiment-quality.py ;;
    experiment-recovery-tests) SCRIPT=.plan/test-experiment-recovery.py ;;
    ui-error-inspect) SCRIPT=.plan/pqc-ui-error-inspect.py ;;
    ui-main-readcheck) SCRIPT=.plan/pqc-ui-main-readcheck.py ;;
    dead-state-inspect) SCRIPT=.plan/p10-dead-state-inspect.py ;;
    dead-state-retire) SCRIPT=.plan/p10-dead-state-inspect.py; ARGUMENT=retire ;;
    dead-state-confirm) SCRIPT=.plan/p10-runtime-recovery-confirm.py ;;
    inspect) SCRIPT=.plan/p10-startup-inspect.py ;;
    retire-configs) SCRIPT=.plan/p10-retire-web-conf.py ;;
    progress) SCRIPT=.plan/p10-progress.py ;;
    namespace-inspect) SCRIPT=.plan/p10-namespace-inspect.py ;;
    namespace-retire) SCRIPT=.plan/p10-namespace-retire.py ;;
    native-inspect) SCRIPT=.plan/p10-native-recovery-run.py; ARGUMENT=inspect ;;
    native-retire) SCRIPT=.plan/p10-native-recovery-run.py; ARGUMENT=retire ;;
    proc-inspect) SCRIPT=.plan/p10-proc-inspect.py ;;
    proc-closed-inspect) SCRIPT=.plan/p10-proc-closed-inspect.py ;;
    parent-proc-probe) SCRIPT=.plan/p10-parent-proc-probe.py ;;
    parent-binding-probe) SCRIPT=.plan/p10-parent-binding-probe.py ;;
    namespace-current-retire) SCRIPT=.plan/p10-current-namespace-recovery-run.py ;;
    namespace-bootstrap2-retire) SCRIPT=.plan/p10-bootstrap2-recovery-run.py ;;
    clean-failure-logs) SCRIPT=.plan/p10-clean-failure-logs.py ;;
    clean-demo-recovery) SCRIPT=.plan/p10-clean-demo-recovery.py ;;
    namespace-browser-recovery) SCRIPT=.plan/p10-browser-namespace-recovery-run.py ;;
    redis-readiness-probe) SCRIPT=.plan/p10-redis-readiness-probe.py ;;
    clean-startup-probe) SCRIPT=.plan/p10-clean-startup-probe.py ;;
    browser-syntax) SCRIPT=browser-syntax ;;
    unstarted-verify-stop) SCRIPT=.plan/p10-unstarted-verify-stop.py ;;
    *) exit 2 ;;
esac
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
DATA_ROOT="$(jq -er '.runtime_data_root' "$REPO_ROOT/.plan/environment.lock.json")"
[[ "$(jq -er '.runtime_repo_root' "$REPO_ROOT/.plan/environment.lock.json")" == "$REPO_ROOT" ]]
[[ "$(jq -er '.runtime_data_root' "$REPO_ROOT/.plan/repo_binding.local.json")" == "$DATA_ROOT" ]]
case "$DATA_ROOT" in /mnt/*|'') exit 2 ;; esac
PRIVATE_PROJECT="$DATA_ROOT/framework/project"
PRIVATE_VENV="$DATA_ROOT/framework/venv"
PRIVATE_PYTHON="$PRIVATE_VENV/bin/python"
UV_BIN="$REPO_ROOT/.runtime/tools/uv"
export UV_PROJECT_ENVIRONMENT="$PRIVATE_VENV" UV_NO_SYNC=1 UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONPATH="$REPO_ROOT"
cd -- "$REPO_ROOT"
if [[ "$SCRIPT" == browser-syntax ]]; then
    exec "$REPO_ROOT/.runtime/tools/node-v24.16.0-linux-x64/bin/node" --check "$REPO_ROOT/deploy/phase1/browser_driver.mjs"
fi
exec "$UV_BIN" run --project "$PRIVATE_PROJECT" --no-sync --offline --python "$PRIVATE_PYTHON" python -B "$SCRIPT" ${ARGUMENT:+"$ARGUMENT"}
