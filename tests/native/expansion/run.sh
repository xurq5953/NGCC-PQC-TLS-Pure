#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(cd "$script_dir/../../.." && pwd -P)"
just_bin="$repo_root/.runtime/tools/just"
uv_bin="$repo_root/.runtime/tools/uv"

if [[ "$(uname -s)" != Linux ]]; then
  echo "P04 expansion gates require the frozen WSL/Linux runtime" >&2
  exit 2
fi
if [[ ! -x "$just_bin" || ! -x "$uv_bin" ]]; then
  echo "frozen project uv/just executables are missing" >&2
  exit 2
fi
just_hash="$(sha256sum -- "$just_bin" | cut -d ' ' -f 1)"
uv_hash="$(sha256sum -- "$uv_bin" | cut -d ' ' -f 1)"
if [[ "$just_hash" != "3ad66571feae522db2cad31b9613bf21035b8a06d2738d6fc8fe6089856f2042" ||
      "$uv_hash" != "96e1603cb62aebb1a804fe9866a5708ee8bba4c39d07202ad29cf256a67366c3" ]]; then
  echo "uv/just digest differs from the frozen P01 toolchain" >&2
  exit 2
fi

target=""
if [[ "$#" -eq 0 ]]; then
  target=verify-all
elif [[ "$#" -eq 1 && "$1" == "--preflight-kem" ]]; then
  target=preflight-kem
elif [[ "$#" -eq 1 && "$1" == "--preflight-registry" ]]; then
  target=preflight-registry
elif [[ "$#" -eq 2 && "$1" == "--case" ]]; then
  case "$2" in
    all) target=verify-all ;;
    P04-G01) target=verify-g01 ;;
    P04-G02) target=verify-g02 ;;
    P04-G03) target=verify-g03 ;;
    P04-G04) target=verify-g04 ;;
    P04-G05) target=verify-g05 ;;
    P04-G06) target=verify-g06 ;;
    *) echo "unknown P04 gate: $2" >&2; exit 2 ;;
  esac
else
  echo "usage: $0 [--case P04-G01..P04-G06|all|--preflight-kem|--preflight-registry]" >&2
  exit 2
fi

cd "$script_dir"
exec "$just_bin" --justfile "$script_dir/Justfile" "$target"
