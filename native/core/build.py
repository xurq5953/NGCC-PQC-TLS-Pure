"""Explicit offline native build step; verify gates never compile or install."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from native import toolchain as subprocess
from native.platform_support import cache_root, data_root

ROOT = Path(__file__).resolve().parents[2]
CACHE = cache_root()


def compile_sources():
    paths = [ROOT / 'native/CMakeLists.txt']
    paths.extend(path for path in (ROOT / 'native').rglob('*') if path.is_file()
                 and not path.is_relative_to(ROOT / 'native/ngcc')
                 and (path.suffix in ('.c', '.h') or path.name == 'CMakeLists.txt'))
    # The separate NGCC provider build records its own sources and modules.
    # Its EVP probe is not compiled into any of these baseline executables.
    paths.extend(path for path in (ROOT / 'tests/native').rglob('*.c'))
    # P04 builds retain upstream mathematical sources unchanged. Bind every
    # compiled source/header, including the upstream hash component, to the
    # executable proof rather than relying on a directory name or Git label.
    upstream = ROOT / '.runtime/upstream/pqmagic'
    paths.extend((upstream / 'sig/aigis-sig/std').glob('*.c'))
    paths.extend((upstream / 'sig/aigis-sig/std').glob('*.h'))
    paths.extend(upstream / name for name in (
        'hash/sm3/x86-64/sm3.c', 'hash/sm3/x86-64/include/sm3.h',
        'hash/sm3/sm3_extended.c', 'include/sm3_extended.h',
        'include/pqmagic_config.h', 'utils/randombytes.h'))
    return {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(set(paths))}


def main():
    os.umask(0o077)
    if CACHE.is_symlink() or CACHE.resolve() != CACHE or CACHE.stat().st_mode & 0o777 != 0o700:
        raise RuntimeError('Frozen native cache requires a canonical private directory')
    sources = compile_sources()
    for suffix, sanitize in (('native', 'OFF'), ('native-asan', 'ON')):
        build = CACHE / suffix
        build.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(['cmake', '-S', str(ROOT / 'native'), '-B', str(build), '-G', 'Ninja',
                        '-DCMAKE_BUILD_TYPE=RelWithDebInfo', '-DPQFIN_SANITIZE=' + sanitize,
                        '-DPQFIN_RUNTIME_ROOT=' + str(data_root() / 'native')], check=True)
        subprocess.run(['cmake', '--build', str(build), '--parallel', '2'], check=True)
        if compile_sources() != sources:
            raise RuntimeError('Native sources changed during the build; rerun after writes finish')
        binaries = {name: hashlib.sha256((build / name).read_bytes()).hexdigest()
                    for name in ('pqfin-native', 'pqfin-parser-test', 'pqfin-openssl-test', 'pqfin-liboqs-test', 'pqfin-native-fault',
                                 'pqfin-aigis-native', 'pqfin-aigis-test', 'pqfin-kem-native', 'pqfin-kem-test')
                    if (build / name).is_file()}
        provenance = dict(version=1, sources=sources, binaries=binaries, sanitize=sanitize,
                          prefix=str(ROOT / '.runtime/crypto/install'))
        path = build / 'build-provenance.json'
        temp = build / 'build-provenance.tmp'
        with temp.open('w', encoding='utf-8', newline='\n') as output:
            json.dump(provenance, output, indent=2); output.write('\n'); output.flush(); os.fsync(output.fileno())
        temp.replace(path)
    print(json.dumps({'builds': ['native', 'native-asan'], 'source_files': len(sources)}))


if __name__ == '__main__':
    main()
