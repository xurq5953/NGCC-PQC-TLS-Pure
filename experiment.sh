#!/usr/bin/env bash
# Public experiment launcher. All runtime operations use the reviewed Just entry.
set -Eeuo pipefail
if [[ $# -ne 1 ]]; then
    printf 'Usage: ./experiment.sh {start|restart|stop|status}\n' >&2
    exit 2
fi
case "$1" in start|restart|stop|status) ;; *)
    printf 'Usage: ./experiment.sh {start|restart|stop|status}\n' >&2
    exit 2 ;;
esac
REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
if [[ ! -x "$REPO_ROOT/.runtime/tools/just" ]]; then
    printf 'Missing prepared Just tool. See docs/wsl-native.md for first-time setup.\n' >&2
    exit 1
fi
cd -- "$REPO_ROOT"
export PATH="$REPO_ROOT/.runtime/tools:/usr/local/bin:/usr/bin:/bin"
export UV_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1
exec "$REPO_ROOT/.runtime/tools/just" --justfile deploy/wsl/Justfile operate "$1"
