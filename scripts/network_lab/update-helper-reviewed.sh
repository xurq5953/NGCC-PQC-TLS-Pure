#!/usr/bin/env bash
# Update only the existing reviewed script. Never installs setuid or kernel code.
set -Eeuo pipefail
[[ "$(id -u)" == 0 && $# == 1 && "$1" == --approved-script-update ]] || exit 2
readonly REPO=/mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS
readonly DEST=/usr/local/libexec/ngcc-network-lab
[[ -d "$DEST" && ! -L "$DEST" ]] || exit 2
[[ -f "$DEST/enter" && ! -L "$DEST/enter" && "$(stat -c '%u:%g:%a:%h' "$DEST/enter")" == 0:1000:4750:1 ]] || exit 2
[[ -f "$DEST/helper.sh" && ! -L "$DEST/helper.sh" && "$(stat -c '%u:%a:%h' "$DEST/helper.sh")" == 0:555:1 ]] || exit 2
[[ -d /run/ngcc-network-lab && ! -L /run/ngcc-network-lab ]] || exit 2
[[ -z "$(find /run/ngcc-network-lab -mindepth 1 -maxdepth 1 -type d -print -quit)" ]] || { printf 'Active network leases prevent helper update\n' >&2; exit 2; }
bash -n "$REPO/scripts/network_lab/helper.sh"
sha256sum "$DEST/enter" "$DEST/sch_netem.ko"
install -o root -g root -m 0555 "$REPO/scripts/network_lab/helper.sh" "$DEST/helper.sh"
printf 'Updated existing helper script only; launcher, kernel module and host routes unchanged.\n'
sha256sum "$DEST/enter" "$DEST/sch_netem.ko" "$DEST/helper.sh"
