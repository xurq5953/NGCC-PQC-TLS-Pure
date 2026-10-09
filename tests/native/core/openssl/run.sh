#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
repo_root=$(CDPATH= cd -- "$script_dir/../../../.." && pwd -P)
openssl_prefix="$repo_root/.runtime/crypto/install"

test -f "$openssl_prefix/include/openssl/evp.h"
test -f "$openssl_prefix/lib/libcrypto.so.3"
test -f "$repo_root/native/core/include/pqfin.h"
test -f "$repo_root/contracts/v1/vectors/ascii/payload.bin"
test -f "$repo_root/contracts/v1/vectors/chinese/payload.bin"

build_dir=$(mktemp -d "${TMPDIR:-/tmp}/pqfin-openssl-test.XXXXXX")
cleanup() {
    case "$(realpath -e -- "$build_dir" 2>/dev/null || true)" in
        "$(realpath -e -- "${TMPDIR:-/tmp}" 2>/dev/null || true)"/pqfin-openssl-test.*)
            rm -rf -- "$build_dir"
            ;;
        *)
            printf '%s\n' 'refusing to remove unexpected test build path' >&2
            ;;
    esac
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

"${CC:-cc}" \
    -std=c11 -O2 -Wall -Wextra -Werror -Wpedantic \
    -I"$repo_root/native/core/include" \
    -I"$openssl_prefix/include" \
    -c "$repo_root/native/baseline/openssl/adapter.c" \
    -o "$build_dir/openssl-adapter-production.o"

"${CC:-cc}" \
    -std=c11 -O1 -g -Wall -Wextra -Werror -Wpedantic \
    -fsanitize=address,undefined -fno-omit-frame-pointer \
    -DPQFIN_TESTING \
    -I"$repo_root/native/core/include" \
    -I"$openssl_prefix/include" \
    "$script_dir/test_adapter.c" \
    "$repo_root/native/baseline/openssl/adapter.c" \
    "$repo_root/native/core/common.c" \
    -L"$openssl_prefix/lib" \
    -Wl,-rpath,"$openssl_prefix/lib" \
    -lcrypto -o "$build_dir/test_adapter"

expected_crypto=$(realpath -e -- "$openssl_prefix/lib/libcrypto.so.3")
resolved_crypto=$(LD_LIBRARY_PATH="$openssl_prefix/lib" ldd "$build_dir/test_adapter" |
    awk '/libcrypto\.so\.3/ {print $3; exit}')
test -n "$resolved_crypto"
resolved_crypto=$(realpath -e -- "$resolved_crypto")
if [ "$resolved_crypto" != "$expected_crypto" ]; then
    printf 'unexpected libcrypto resolution: %s\n' "$resolved_crypto" >&2
    exit 1
fi

env -u OPENSSL_CONF \
    LD_LIBRARY_PATH="$openssl_prefix/lib" \
    OPENSSL_MODULES="$openssl_prefix/lib/ossl-modules" \
    ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 \
    UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1 \
    "$build_dir/test_adapter" \
    "$repo_root/contracts/v1/vectors/ascii/payload.bin" \
    "$repo_root/contracts/v1/vectors/chinese/payload.bin"
