#!/usr/bin/env bash
# A host-side installer. Existing ./experiment.sh continues to use its WSL runtime.
set -Eeuo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
exec bash "$root/deploy/portable/install.sh" "$@"
