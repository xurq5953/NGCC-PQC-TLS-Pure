#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd -P)"
prefix="$repo_root/.runtime/crypto/install"
binding="$repo_root/.plan/repo_binding.local.json"

if [[ ! -f "$binding" ]]; then
  echo "missing frozen local repo binding: $binding" >&2
  exit 2
fi
runtime_build_root="$(awk -F '"' '$2 == "runtime_build_root" { print $4; count++ } END { if (count != 1) exit 1 }' "$binding")" || {
  echo "binding must contain exactly one runtime_build_root" >&2
  exit 2
}
project_id="$(awk -F '"' '$2 == "project_id" { print $4; count++ } END { if (count != 1) exit 1 }' "$repo_root/.plan/project.json")" || {
  echo "project file must contain exactly one project_id" >&2
  exit 2
}
expected_build_root="/home/$(id -un)/.cache/ngcc-pqfin/$project_id"
if [[ "$runtime_build_root" != "$expected_build_root" ||
      ! -d "$runtime_build_root" ||
      "$(realpath -e -- "$runtime_build_root")" != "$runtime_build_root" ]]; then
  echo "runtime_build_root does not match the canonical project cache path" >&2
  exit 2
fi
if [[ "$(stat -c '%U:%a' -- "$runtime_build_root")" != "$(id -un):700" ]]; then
  echo "runtime_build_root must be owned by the current user with mode 0700" >&2
  exit 2
fi

test_root="$runtime_build_root/native-tests"
build_dir="$test_root/kem"
if [[ -L "$test_root" || -L "$build_dir" ]]; then
  echo "refusing symlinked test build path" >&2
  exit 2
fi
mkdir -p -- "$build_dir"
chmod 700 -- "$test_root" "$build_dir"
if [[ "$(realpath -e -- "$build_dir")" != "$build_dir" ||
      "$(stat -c '%U:%a' -- "$build_dir")" != "$(id -un):700" ]]; then
  echo "test build directory must be canonical, user-owned and mode 0700" >&2
  exit 2
fi

if [[ ! -f "$prefix/include/oqs/kem_ml_kem.h" ||
      ! -f "$prefix/lib/liboqs.so" ||
      ! -f "$prefix/lib/libcrypto.so.3" ]]; then
  echo "locked P01 liboqs/OpenSSL prefix is incomplete: $prefix" >&2
  exit 2
fi

binary="$build_dir/test-mlkem-adapter"
cc -std=c11 -O1 -g -Wall -Wextra -Wpedantic -Werror \
  -fsanitize=address,undefined -fno-omit-frame-pointer \
  -I "$repo_root/native/core/include" \
  -I "$repo_root/native/kem/include" \
  -I "$prefix/include" \
  "$repo_root/tests/native/expansion/kem/test_adapter.c" \
  "$repo_root/native/kem/adapter.c" \
  "$repo_root/native/core/common.c" \
  -L "$prefix/lib" -Wl,-rpath,"$prefix/lib" \
  -Wl,--wrap=RAND_bytes -loqs -lcrypto -o "$binary"

ldd_output="$(ldd "$binary")"
printf '%s\n' "$ldd_output"
grep -F "$prefix/lib/liboqs.so" <<<"$ldd_output" >/dev/null || {
  echo "test binary is not linked to locked liboqs" >&2
  exit 3
}
grep -F "$prefix/lib/libcrypto.so.3" <<<"$ldd_output" >/dev/null || {
  echo "test binary is not linked to project-local OpenSSL" >&2
  exit 3
}

"$binary"
