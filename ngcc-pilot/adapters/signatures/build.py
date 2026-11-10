"""Build non-ICCS signatures only, preserving official algorithm source bytes."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))

import argparse
import ctypes
import hashlib
import json
import platform
import sys
import zipfile
from pathlib import Path

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import harness

RECIPES = {
    'BiT': ('bit-128-shake', 'Implementations/Reference_Implementation/BiT-128', 'BiT', '128-shake', ['-DNGCC_BIT', '-DBIT_USE_SHAKE=1'], 'fips202.c ntt.c packing.c poly.c polyvec.c sample.c sign.c symmetric.c'),
    'COMPASS-SIG': ('compass-sig-128-shake', 'Implementations/Reference_Implementation', 'COMPASS-SIG', '128-shake', ['-DCOMPASS_SIG_MODE=128'], 'sign.c packing.c polyvec.c poly.c ntt.c reduce.c rounding.c symmetric-shake.c fips202.c'),
    'DARTS': ('darts-128-shake', 'Implementations/Additional_Implementation/DARTS_FIPS202/Implementations/Reference_Implementation/DARTS128', 'DARTS', '128-shake', ['-DNGCC_DARTS', '-DSIGN_MODE=128'], 'sign.c packing.c polyvec.c poly.c ntt.c reduce.c sampler.c encoding.c polyfix.c polymat.c fft.c fixpoint.c fips202.c symmetric-shake.c'),
}
BLOCKED = {
    'Aigis-Sig+': ('aigis-sig-plus-i-sha3', 'Official Reference I has the previously evidenced challenge-sign consumption and out-of-bounds unpack defects. Existing local-fix1 algorithm patches are excluded by this task; no upstream algorithm repairs applied.'),
    'cedrus+c': ('cedrus-c-160f', 'All supplied Reference and Optimized parameter paths use ICCS auxfunc sm3hash/pseudoXOF in hash_sm3.c and thash_sm3_simple.c. No supplied non-ICCS hash branch was found; replacing the algorithm hash is outside adaptation scope.'),
    'cedrus-α': ('cedrus-alpha-160f', 'All supplied Reference and Optimized parameter paths use ICCS auxfunc sm3hash/pseudoXOF in hash_sm3.c and thash_sm3_simple.c. No supplied non-ICCS hash branch was found.'),
    'Chinith': ('chinith-sm4th-d3-128f-loose', 'Reference and Optimized variants call ICCS auxfunc from random_oracle.c, bavc.c and sig_impl.c. No supplied non-ICCS hash branch was found.'),
    'CS': ('cs-128', 'Reference and Optimized symmetric.h maps algorithm H/G to ICCS pseudoXOF and stateful squeezing to ICCS DRNG. No supplied non-ICCS hash branch was found.'),
    'Facto-DSA': ('facto-dsa-128', 'Reference/Optimized/Resource SIG_AlgorithmInstance.c uses ICCS sm3hash and pseudoXOF. No supplied non-ICCS hash branch was found.'),
    'DOVE': ('dove', 'Official nested reference RAR was unpacked with Windows 7-Zip after Linux 7z rejected its compression method. Both DOVE_classic_ref and DOVE_pkc_skc_ref SIG_AlgorithmInstance.c directly call ICCS pseudoXOF for key expansion, message hashing and signing. No non-ICCS branch found in the supplied runtime implementations.'),
}

def save(rows: list[dict]) -> None:
    temp = HERE / 'result.json.tmp'
    temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temp.replace(HERE / 'result.json')

def build(row: dict, recipe: tuple) -> None:
    ident, rel, family, parameter, flags, files = recipe
    source = ROOT / row['upstream_root'] / rel
    archive = ROOT / row['archive']
    if harness.digest(archive) != row['archive_sha256']:
        raise RuntimeError('Archive SHA256 mismatch')
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            if info.filename.startswith(rel + '/') and not info.is_dir():
                path = ROOT / row['upstream_root'] / info.filename
                target_root = (ROOT / row['upstream_root']).resolve()
                if not path.resolve().is_relative_to(target_root) or ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    raise RuntimeError(f'Unsafe source archive member: {info.filename}')
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(z.read(info))
                if hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(z.read(info)).digest():
                    raise RuntimeError(f'Official source differs from ZIP: {info.filename}')
    out = HERE / 'build' / ident
    out.mkdir(parents=True, exist_ok=True)
    getter = 'ngcc_' + ident.replace('-', '_') + '_get_v1'
    module = out / 'adapter.so'
    implementation = 'official-' + row['archive_sha256'][:16] + '-reference'
    row.update(id=ident, family=family, getter=getter, module=module.relative_to(ROOT).as_posix(), reference_path=rel,
               hash_variant='official SHAKE/SHA3 non-ICCS branch', implementation='Reference', claimed_security_bits=128,
               descriptor_identity=dict(algorithm_id=family, parameter_id=parameter, implementation_id=implementation),
               build_recipe='adapters/signatures/build.py', signature_length_mode='fixed')
    export = out / 'exports.map'
    export.write_text('{ global: ' + getter + '; local: *; };\n')
    cmd = ['gcc', '-std=c11', '-O3', '-fomit-frame-pointer', '-march=x86-64', '-mno-avx', '-fPIC', '-fvisibility=hidden', '-shared', '-Wl,-z,defs', '-Wl,--version-script=' + str(export), '-I' + str(source), '-I' + str(ROOT / 'include'), *flags,
           '-DNGCC_GETTER=' + getter, '-DNGCC_ALGORITHM="' + family + '"', '-DNGCC_PARAMETER="' + parameter + '"', '-DNGCC_IMPLEMENTATION="' + implementation + '"', str(HERE / 'adapter.c'), str(HERE / 'os_random.c'), *[str(source / f) for f in files.split()], '-lm', '-o', str(module)]
    result = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, timeout=180)
    log = HERE / 'evidence' / (ident + '-build.json')
    log.parent.mkdir(exist_ok=True)
    log.write_text(json.dumps(dict(command=cmd, cwd=str(HERE), exit_code=result.returncode, stdout=result.stdout, stderr=result.stderr, compiler=subprocess.check_output(['gcc', '--version'], text=True).splitlines()[0], platform=platform.platform(), source_sha256={f:harness.digest(source/f) for f in files.split()}, wrapper_sha256={f:harness.digest(HERE/f) for f in ('adapter.c','os_random.c')}), indent=2)+'\n')
    row['build_evidence'] = log.relative_to(ROOT).as_posix()
    if result.returncode:
        row.update(build_status='fail', primitive_status='blocked', blocked_reason=result.stderr[-3000:])
        return
    row['build_status'] = 'pass'
    lib = ctypes.CDLL(str(module))
    fn = getattr(lib, getter)
    fn.restype = ctypes.POINTER(harness.Algorithm)
    descriptor = fn().contents
    row['sizes'] = {k: int(getattr(descriptor, k)) for k in ('public_key_bytes','secret_key_bytes','signature_bytes_max','ciphertext_bytes','shared_secret_bytes')}
    row['module_sha256'] = harness.digest(module)
    rowfile = out / 'item.json'
    rowfile.write_text(json.dumps(row))
    try:
        check = subprocess.run([sys.executable, str(HERE / 'build.py'), '--one', str(rowfile)], capture_output=True, text=True, timeout=120)
        evidence = dict(exit_code=check.returncode, stdout=check.stdout, stderr=check.stderr)
        results = [line for line in check.stdout.splitlines() if line.startswith('NGCC_RESULT=')]
        if check.returncode or not results:
            row.update(primitive_status='fail', blocked_reason='Unmodified official primitive failed; see primitive evidence')
        else:
            data = json.loads(results[-1].split('=',1)[1])
            row.update(primitive_status='pass', primitive_checks=data['checks'])
            evidence['result'] = data
    except subprocess.TimeoutExpired:
        evidence = dict(timeout_seconds=120)
        row.update(primitive_status='blocked', blocked_reason='Unmodified official primitive exceeded 120 seconds')
    testlog = HERE / 'evidence' / (ident + '-primitive.json')
    testlog.write_text(json.dumps(evidence, indent=2)+'\n')
    row['primitive_evidence'] = testlog.relative_to(ROOT).as_posix()

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--one')
    parser.add_argument('--algorithm')
    args = parser.parse_args()
    if args.one:
        print('NGCC_RESULT=' + json.dumps(harness.primitive(json.loads(Path(args.one).read_text()))))
        return
    sources = json.loads((HERE / 'sources.json').read_text(encoding='utf-8'))
    previous = {r['archive']: r for r in json.loads((HERE / 'result.json').read_text(encoding='utf-8'))} if (HERE / 'result.json').exists() else {}
    rows = []
    for source in sources:
        key = Path(source['archive']).stem
        row = {k:v for k,v in source.items() if k != 'api_paths'}
        row.update(build_status='not_run', primitive_status='not_run', evp_status='not_run', tls_status='not_run')
        if key in BLOCKED:
            ident, reason = BLOCKED[key]
            row.update(id=ident, primitive_status='blocked', blocked_reason=reason)
        elif key in RECIPES:
            if args.algorithm and args.algorithm != key:
                row = previous.get(source['archive'], row)
            else:
                build(row, RECIPES[key])
        else:
            row.update(id=key.lower(), primitive_status='not_run', blocked_reason='Inspection in progress')
        rows.append(row)
        save(rows)
        print(f"{key}: {row['primitive_status']}", flush=True)

if __name__ == '__main__':
    main()
