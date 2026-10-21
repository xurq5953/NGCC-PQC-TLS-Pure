#!/usr/bin/env bash
# Explicit reviewed installation only; never invoked by ordinary start/status.
set -Eeuo pipefail
[[ "$(id -u)" == 0 && $# == 1 && "$1" == --approved-f03 ]] || exit 2
readonly REPO=/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS
readonly DATA=/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c
readonly MODULE="$DATA/benchmark/network-build/objects-6ac7abbd97a07d5b0bc4bbdb0f3b364f8eb2a22b/net/sched/sch_netem.ko"
readonly DEST=/usr/local/libexec/ngcc-network-lab
readonly MODULE_SHA=c28f61da348b3b1f8fca3408abd9f054bfd9f8700f98341caa91b99f861472ca
readonly MODULE_SOURCE_VERSION=B618FB8E5570E99C444AFBD
[[ "$(sha256sum "$MODULE" | cut -d ' ' -f 1)" == "$MODULE_SHA" ]] || exit 2
[[ "$(uname -r)" == 5.15.167.4-microsoft-standard-WSL2 && "$(modinfo -F name "$MODULE")" == sch_netem ]] || exit 2
[[ "$(modinfo -F vermagic "$MODULE")" == "5.15.167.4-microsoft-standard-WSL2 SMP mod_unload modversions " ]] || exit 2
for path in /usr/local /usr/local/libexec; do [[ ! -L "$path" ]] || exit 2; done
[[ ! -L "$DEST" && ! -L /run/ngcc-network-lab ]] || exit 2
if [[ -d /sys/module/sch_netem ]]; then
    [[ -r /sys/module/sch_netem/srcversion && "$(cat /sys/module/sch_netem/srcversion)" == "$MODULE_SOURCE_VERSION" ]] || { printf 'A different netem module is already loaded; preserving it\n' >&2; exit 2; }
fi
if [[ -d /run/ngcc-network-lab && -n "$(find /run/ngcc-network-lab -mindepth 1 -maxdepth 1 -type d -print -quit)" ]]; then printf 'Active network ownership records prevent helper replacement\n' >&2; exit 2; fi
install -d -o root -g root -m 0755 "$DEST"
install -d -o root -g root -m 0700 /run/ngcc-network-lab
install -o root -g root -m 0555 "$REPO/scripts/network_lab/helper.sh" "$DEST/helper.sh"
install -o root -g 1000 -m 4750 "$REPO/.runtime/network-lab-launcher" "$DEST/enter"
install -o root -g root -m 0444 "$MODULE" "$DEST/sch_netem.ko"
[[ "$(sha256sum "$DEST/sch_netem.ko" | cut -d ' ' -f 1)" == "$MODULE_SHA" ]] || exit 2
if [[ ! -d /sys/module/sch_netem ]]; then /usr/sbin/insmod "$DEST/sch_netem.ko"; fi
printf 'Installed owned helper and loaded matching netem module; no kernel replacement or host route changes.\n'
sha256sum "$DEST/enter" "$DEST/helper.sh" "$DEST/sch_netem.ko"
