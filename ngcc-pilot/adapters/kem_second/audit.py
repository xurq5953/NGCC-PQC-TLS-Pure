"""Audit all official implementations without inventing a non-ICCS algorithm."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REFERENCES = {
    'BRA': 'BRA-128',
    'BRQC': 'BRQC-128',
    'BW-KEM': 'BW_KEM_C128',
    'CheetahKEM': 'Cheetah128',
    'C-Multi-UR-AG': 'CMultiURAG-128',
}
REASONS = {
    'BRA': 'Reference and optimized KEM cores unconditionally call ICCS pseudohash(512, ...) for the FO transform. Bundled XKCP does not supply an alternative KEM hash selection.',
    'BRQC': 'Reference and optimized KEM cores unconditionally call ICCS pseudohash(512, ...) for the FO transform. Bundled XKCP does not supply an alternative KEM hash selection.',
    'BW-KEM': 'Reference, AVX2 and ARM implementations route all hash/XOF operations through symmetric-iccs.c; the official Reference README explicitly states this. No non-ICCS backend is provided.',
    'CheetahKEM': 'Reference, optimized and additional implementations directly call ICCS pseudoXOF and sm3hash in KEM_Cheetah.c. No selectable non-ICCS runtime path is provided.',
    'C-Multi-UR-AG': 'Reference and optimized KEM cores unconditionally call ICCS pseudohash(512, ...) for the FO transform. Bundled XKCP does not supply an alternative KEM hash selection.',
}

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def main() -> None:
    sources = json.loads((HERE / 'sources.json').read_text(encoding='utf-8-sig'))
    results = []
    for ordinal, source in enumerate(sources, 6):
        family = source['family']
        archive = ROOT / source['archive']
        archive_hash = sha(archive.read_bytes())
        if source.get('archive_sha256') and source['archive_sha256'] != archive_hash:
            raise RuntimeError(f'Archive changed: {family}')
        source.update(archive_sha256=archive_hash, archive_size_bytes=archive.stat().st_size)
        evidence = []
        with zipfile.ZipFile(archive) as package:
            names = package.namelist()
            # Enumerate every parameter and implementation class, including ARM.
            if family == 'BW-KEM':
                cores = [n for n in names if n.endswith('/symmetric-iccs.c')]
            elif family == 'CheetahKEM':
                cores = [n for n in names if n.endswith('/KEM_Cheetah.c')]
            else:
                cores = [n for n in names if n.endswith('/src/kem.c')]
            if not cores:
                raise RuntimeError(f'No expected core files found: {family}')
            for name in cores:
                data = package.read(name)
                lines = data.decode('utf-8', errors='replace').splitlines()
                matches = [{'line': i, 'text': line.strip()} for i, line in enumerate(lines, 1) if re.search(r'\b(?:pseudohash|pseudoXOF|sm3hash)\s*\(', line)]
                if not matches:
                    raise RuntimeError(f'Review possible non-ICCS variant: {family}: {name}')
                evidence.append({'archive_member': name, 'sha256': sha(data), 'iccs_calls': matches})
            backend_names = [n for n in names if n.startswith('Implementations/') and re.search(r'/(?:symmetric[^/]*|fips202[^/]*|sha3[^/]*)\.[ch]$', n)]
        item = {
            **source, 'ordinal': ordinal, 'id': family.lower() + '-128-unadapted',
            'kind': 'kem', 'reference_path': 'Implementations/Reference_Implementation/' + REFERENCES[family],
            'hash_variant': 'ICCS-only: excluded by user requirement',
            'implementation': 'Reference (inspected; not adapted)',
            'claimed_security_bits': 128, 'getter': None, 'module': None,
            'sizes': None, 'descriptor_identity': None,
            'inspect_status': 'pass', 'build_status': 'blocked', 'primitive_status': 'blocked',
            'evp_status': 'not_run', 'tls_status': 'not_run', 'enabled': False,
            'blocked_reason': REASONS[family], 'blocked_reason_code': 'NO_NON_ICCS_RUNTIME_PATH',
            'implementation_sources_modified': False,
            'evidence': {'reviewed_core_count': len(evidence), 'core_files': evidence, 'symmetric_backend_inventory': backend_names},
        }
        results.append(item)
    (HERE / 'sources.json').write_text(json.dumps(sources, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    report = {'schema_version': 1, 'scope': 'Official KEM entries 6-10 in website order; no algorithm source modifications',
              'inspection_command': '.runtime/tools/uv run --no-project --python 3.12 ngcc-pilot/adapters/kem_second/audit.py',
              'inspection_exit_code': 0, 'algorithms': results}
    (HERE / 'result.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    for item in results:
        print(f"{item['family']}: blocked, reviewed {item['evidence']['reviewed_core_count']} implementation/parameter cores")

if __name__ == '__main__':
    main()
