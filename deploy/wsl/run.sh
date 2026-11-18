#!/usr/bin/env bash
set -Eeuo pipefail
binding=.plan/repo_binding.local.json
[[ -f "$binding" ]] || { echo 'Run native WSL preparation first. See docs/wsl-native.md.' >&2; exit 1; }
export UV_PROJECT_ENVIRONMENT="$(jq -er .python_environment "$binding")"
export PATH="$PWD/.runtime/tools:/usr/local/bin:/usr/bin:/bin"
export UV_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1
if [[ "${1:-}" == network-helper ]]; then
    exec "$PWD/.runtime/tools/uv" run --no-sync --offline python -m deploy.wsl.network_helper
fi
exec "$PWD/.runtime/tools/uv" run --no-sync --offline python -m deploy.wsl.control "$@"
