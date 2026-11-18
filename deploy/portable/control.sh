#!/usr/bin/env bash
set -Eeuo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
work="$root/.runtime/portable/install"
[[ $# == 1 && -f "$work/context" && -f "$work/backend" ]] || { echo 'Usage: bash experiment-portable.sh start|stop|status|logs|login (run install.sh first)' >&2; exit 2; }
context="$(cat "$work/context")"
backend="$(cat "$work/backend")"
compose() {
    if [[ "$backend" == lima ]]; then
        limactl shell ngcc-pqc-pure sudo docker compose --project-directory "$context" "$@"
    elif [[ "$backend" == docker ]]; then
        docker compose --project-directory "$context" "$@"
    else exit 2; fi
}
case "$1" in
    start)
        if [[ "$backend" == lima ]]; then limactl start --tty=false ngcc-pqc-pure; limactl shell ngcc-pqc-pure sudo modprobe sch_netem; fi
        compose up --detach --wait --wait-timeout 900 ;;
    stop) compose stop ;;
    status) compose ps ;;
    logs) compose logs --tail 100 --follow ;;
    login) compose exec -T --user 1000 experiment cat /home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/portable/login.json ;;
    *) echo 'Unknown operation; use start|stop|status|logs|login.' >&2; exit 2 ;;
esac
