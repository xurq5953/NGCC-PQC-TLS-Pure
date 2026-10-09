#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
case "${1:-}" in init|start|stop|status) action="$1" ;; *) exit 2 ;; esac
[[ $# == 1 ]] || exit 2
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
repo="$(cd -- "$script_dir/../.." && pwd -P)"
binding="$repo/.plan/repo_binding.local.json"
[[ -f "$binding" && ! -L "$binding" ]] || exit 2
[[ "$(jq -er '.runtime_kind' "$binding")" == wsl ]] || exit 2
[[ "$(jq -er '.wsl_distro' "$binding")" == Ubuntu-24.04 ]] || exit 2
[[ "$(jq -er '.runtime_repo_root' "$binding")" == "$repo" ]] || exit 2
private_root="$(jq -er '.runtime_data_root' "$binding")"
case "$private_root" in /home/*/.local/state/ngcc-pqfin/*) ;; *) exit 2 ;; esac
[[ -d "$private_root" && ! -L "$private_root" && "$(stat -c '%a' "$private_root")" == 700 ]] || exit 2
export UV_PROJECT_ENVIRONMENT="$private_root/framework/venv" PYTHONDONTWRITEBYTECODE=1
export PATH="$repo/.runtime/tools:/usr/local/bin:/usr/bin:/bin"
cd -- "$repo"
uv_run=("$repo/.runtime/tools/uv" run --project "$private_root/framework/project" --no-sync --offline python -B)
gateway() {
    "${uv_run[@]}" -c "import json; from profiles.tls import gateway; print(json.dumps(getattr(gateway, '$1')()))"
}
case "$action" in
    init) "${uv_run[@]}" "$script_dir/bank_runtime.py" init ;;
    start) "${uv_run[@]}" "$script_dir/bank_runtime.py" start; gateway start ;;
    stop) gateway stop; "${uv_run[@]}" "$script_dir/bank_runtime.py" stop ;;
    status) gateway status; "${uv_run[@]}" "$script_dir/bank_runtime.py" status ;;
esac
