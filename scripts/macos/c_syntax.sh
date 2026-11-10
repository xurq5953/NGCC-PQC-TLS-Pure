#!/usr/bin/env bash
# Syntax only. No object files, libraries, binaries or benchmark execution.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $(uname -s) == Linux ]] || { echo 'Use WSL/Linux for the development-host C syntax audit.' >&2; exit 2; }
prefix="$PWD/.runtime/crypto/install"
count=0
for source in native/nist/randombytes.c ngcc-pilot/adapters/{aigis,aigis_reference_kem,full_reference,more_signatures,other_kem,signatures}/os_random.c ngcc-pilot/adapters/full_reference/pike_rng.c ngcc-pilot/adapters/trine/randombytes_os.c; do
    flags=()
    case "$source" in
        */aigis/os_random.c|*/aigis_reference_kem/os_random.c)
            flags=(-DNGCC_AIGIS_ENC -Ingcc-pilot/adapters/aigis_reference_kem/build/original-source) ;;
        */pike_rng.c)
            flags=(-Ingcc-pilot/adapters/full_reference/source/QIMEN-PIKE/src/ngcc/common) ;;
        */signatures/os_random.c)
            flags=(-I.runtime/upstream/pqmagic/utils) ;;
        */trine/randombytes_os.c)
            flags=(-Ingcc-pilot/upstream/TRINE/Implementations/Reference_Implementation/TRINE-128-balanced) ;;
    esac
    cc -std=c11 -D_DEFAULT_SOURCE -Wall -Wextra -Werror -fsyntax-only "${flags[@]}" "$source"
    count=$((count + 1))
done
cc -std=gnu11 -Wall -Wextra -Werror -fsyntax-only -I"$prefix/include" benchmark/stage_timing/openssl.c
cc -std=c11 -Wall -Wextra -Werror -fsyntax-only -Inative/core/include -I"$prefix/include" tests/native/core/test_faults.c tests/native/core/liboqs/test_adapter.c
cc -std=c11 -Wall -Wextra -Werror -fsyntax-only -Inative/core/include -Inative/kem/include -I"$prefix/include" tests/native/expansion/kem/test_adapter.c
printf 'C syntax checks passed: %d translation units. Apple SDK compilation remains pending.\n' "$((count + 4))"
