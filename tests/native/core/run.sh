#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(cd "$script_dir/../../.." && pwd -P)"
project_id="75254d37-4d73-4381-a770-e906c23fa76c"
uv="$repo_root/.runtime/tools/uv"
project="/home/xurq/.local/state/ngcc-pqfin/$project_id/framework/project"
venv="/home/xurq/.local/state/ngcc-pqfin/$project_id/framework/venv"
python="/home/xurq/.local/state/ngcc-pqfin/$project_id/framework/python/cpython-3.12.15-linux-x86_64-gnu/bin/python3.12"
build_root="/home/xurq/.cache/ngcc-pqfin/$project_id"

if [[ ! -x "$uv" || ! -f "$project/pyproject.toml" || ! -x "$venv/bin/python" || ! -x "$python" ]]; then
    printf 'frozen P01 uv/project/Python environment is incomplete\n' >&2
    exit 2
fi
export UV_PROJECT_ENVIRONMENT="$venv"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$repo_root${PYTHONPATH:+:$PYTHONPATH}"
export PQFIN_FAULT_NATIVE_BINARY="$build_root/native/pqfin-native-fault"
export PQFIN_SANITIZED_NATIVE_BINARY="$build_root/native-asan/pqfin-native"
exec "$uv" run --project "$project" --no-sync --offline --python "$python" python -B "$script_dir/gates.py" "$@"
