#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
readonly data=/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c
[[ $(uname -m) == x86_64 && $(id -u) == 0 ]] || { echo 'Use the linux/amd64 appliance entrypoint as root.' >&2; exit 2; }
[[ ! -L "$data" && -d "$data" ]] || exit 2
# A new Docker volume starts empty. Never recursively change existing data.
if [[ $(stat -c %u "$data") == 0 && -z $(find "$data" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
    chown 1000:1000 "$data"
fi
[[ $(stat -c %u:%g "$data") == 1000:1000 ]] || { echo 'Data volume must belong to 1000:1000.' >&2; exit 2; }
chmod 0700 "$data"
exec /usr/bin/setpriv --reuid=1000 --regid=1000 --init-groups /opt/venv/bin/python -m deploy.portable.runtime serve
