#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo_root=$(CDPATH= cd -- "$script_dir/../../../.." && pwd)

if [ "$#" -gt 1 ]; then
    echo "usage: $0 [path-to-pqfin-aigis-test]" >&2
    exit 2
fi

if [ "$#" -eq 1 ]; then
    case "$1" in
        /*) test_binary=$1 ;;
        *) test_binary=$repo_root/$1 ;;
    esac
else
    test_binary=/home/xurq/.cache/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/native/pqfin-aigis-test
fi

if [ ! -x "$test_binary" ]; then
    echo "Aigis isolated test binary is missing or not executable: $test_binary" >&2
    exit 2
fi

exec "$test_binary"
