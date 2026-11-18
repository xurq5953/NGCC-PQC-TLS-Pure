#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
work="$root/.runtime/portable/install"
bundle='' expected='' repository='' version='' backend=''
verify_requested=false
checksum_option=--no-checksums
usage() {
    cat <<'HELP'
Usage:
  bash install.sh --bundle /path/ngcc-portable-linux-amd64.tar.gz [--sha256 HASH]
  bash install.sh --repo OWNER/REPO --version TAG
Options:
  --backend docker|lima   Default: lima on macOS; docker on x86_64 Linux/WSL.
Checksum verification is optional. Use --sha256 HASH to request it explicitly.
macOS prerequisites: brew install lima qemu lima-additional-guestagents uv
Linux/WSL prerequisites: uv, Docker Engine + Compose v2, kernel sch_netem.
HELP
}
while [[ $# -gt 0 ]]; do
    case "$1" in
        --bundle|--sha256|--repo|--version|--backend)
            [[ $# -ge 2 ]] || { usage; exit 2; }
            case "$1" in
                --bundle) bundle="$2" ;; --sha256) expected="$2"; verify_requested=true ;;
                --repo) repository="$2" ;; --version) version="$2" ;; --backend) backend="$2" ;;
            esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage; exit 2 ;;
    esac
done
command -v uv >/dev/null || { echo 'Install uv first: https://docs.astral.sh/uv/getting-started/installation/' >&2; exit 2; }
if [[ -z "$backend" ]]; then
    case "$(uname -s)" in Darwin) backend=lima ;; Linux) backend=docker ;; *) echo 'Use WSL Ubuntu on Windows.' >&2; exit 2 ;; esac
fi
[[ "$backend" == lima || "$backend" == docker ]] || exit 2
if [[ "$backend" == docker ]]; then
    [[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] || { echo 'Use --backend lima for a full x86_64 Linux guest on Mac/ARM.' >&2; exit 2; }
    docker compose version >/dev/null
    [[ "$(docker info --format '{{.Architecture}}')" =~ ^(x86_64|amd64)$ ]] || { echo 'Docker daemon must use an x86_64 Linux kernel.' >&2; exit 2; }
else
    command -v limactl >/dev/null || { echo 'Install Lima + QEMU + lima-additional-guestagents first.' >&2; exit 2; }
fi
mkdir -p "$work"
if [[ -n "$repository" || -n "$version" ]]; then
    [[ -z "$bundle" && "$repository" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && "$version" =~ ^[A-Za-z0-9_.-]+$ ]] || { usage; exit 2; }
    command -v gh >/dev/null || { echo 'Install GitHub CLI and run gh auth login (also supports private repositories).' >&2; exit 2; }
    mkdir -p "$work/download"
    gh release download "$version" --repo "$repository" --pattern ngcc-portable-linux-amd64.tar.gz --dir "$work/download" --clobber
    bundle="$work/download/ngcc-portable-linux-amd64.tar.gz"
fi
[[ -f "$bundle" ]] || { usage; exit 2; }
bundle="$(cd -- "$(dirname -- "$bundle")" && pwd -P)/$(basename -- "$bundle")"
# The digest names the release cache; it is not an installation acceptance gate.
if command -v sha256sum >/dev/null; then actual="$(sha256sum "$bundle" | cut -d ' ' -f 1)"; else actual="$(shasum -a 256 "$bundle" | cut -d ' ' -f 1)"; fi
if [[ "$verify_requested" == true ]]; then
    [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || { echo '--sha256 needs a 64-character SHA-256 digest.' >&2; exit 2; }
    [[ "$actual" == "$expected" ]] || { echo 'Bundle SHA-256 mismatch; nothing installed.' >&2; exit 2; }
    checksum_option=--checksums
fi
context="$work/releases/$actual/context"
if [[ ! -d "$context" ]]; then
    mkdir -p "$(dirname -- "$context")"
    (cd "$root" && uv run --no-project --python 3.12 python -m deploy.portable.bundle extract "$bundle" "$context" "$checksum_option")
else
    (cd "$root" && uv run --no-project --python 3.12 python -m deploy.portable.bundle verify "$context" "$checksum_option")
fi
if [[ "$backend" == lima ]]; then
    vm=ngcc-pqc-pure
    if ! limactl list --format '{{.Name}}' | awk -v name="$vm" '$0 == name {found=1} END {exit !found}'; then
        limactl start --name="$vm" --tty=false "$root/deploy/portable/lima.yaml"
    else
        limactl start --tty=false "$vm"
    fi
    [[ "$(limactl shell "$vm" uname -m)" == x86_64 ]] || { echo 'Existing ngcc-pqc-pure VM is not x86_64.' >&2; exit 2; }
    guest_home="$(limactl shell "$vm" printenv HOME)"
    [[ "$guest_home" == /* && "$guest_home" != *$'\n'* ]] || { echo 'Cannot determine guest home.' >&2; exit 2; }
    guest="$guest_home/.local/share/ngcc-portable/releases/$actual"
    limactl shell "$vm" mkdir -p "$guest"
    limactl copy --recursive "$context" "$vm:$guest/"
    limactl shell "$vm" sudo modprobe sch_netem
    limactl shell "$vm" sudo docker compose --project-directory "$guest/context" build
    limactl shell "$vm" sudo docker compose --project-directory "$guest/context" up --detach --wait --wait-timeout 900
    printf '%s\n' "$guest/context" > "$work/context"
else
    docker compose --project-directory "$context" build
    docker compose --project-directory "$context" up --detach --wait --wait-timeout 900
    printf '%s\n' "$context" > "$work/context"
fi
printf '%s\n' "$backend" > "$work/backend"
echo 'Installed: http://127.0.0.1:19538'
echo 'Read the new local login with: bash experiment-portable.sh login'
