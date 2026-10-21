#!/usr/bin/env bash
set -Eeuo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
[[ $# -ge 1 && ( "$1" == profiles.tls.benchmark_materials || "$1" == benchmark.registration ) ]] || exit 2
DATA_ROOT="$(jq -er '.runtime_data_root' .plan/repo_binding.local.json)"
export UV_PROJECT_ENVIRONMENT="$DATA_ROOT/framework/venv" UV_NO_SYNC=1 PYTHONPATH="$PWD"
exec .runtime/tools/uv run --offline python -m "$@"
