"""Save compact source-line evidence for the accepted and excluded hash paths."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TARGETS = {
    'Aigis-Sig+': ('Implementations/Implementations/Reference_Implementation/Aigis-Sig+-I/poly.c', r'signs = 0|polyz_unpack'),
    'BiT': ('Implementations/Reference_Implementation/BiT-128/symmetric.c', r'BIT_USE_SHAKE|shake256|sha3_256'),
    'cedrus+c': ('Implementations/Reference_Implementation/CEDRUSC-160f/hash_sm3.c', r'auxfunc|sm3hash|pseudoXOF'),
    'cedrus-α': ('Implementations/Reference_Implementation/CEDRUSALPHA-160f/hash_sm3.c', r'auxfunc|sm3hash|pseudoXOF'),
    'Chinith': ('Implementations/Reference_Implementation/sm4th_d3_128f_loose/random_oracle.c', r'auxfunc|pseudoXOF'),
    'COMPASS-SIG': ('Implementations/Reference_Implementation/symmetric-shake.c', r'fips202|shake128|shake256'),
    'CS': ('Implementations/Reference_Implementation/CS-128/symmetric.h', r'auxfunc|pseudoXOF|get_random_number'),
    'DARTS': ('Implementations/Additional_Implementation/DARTS_FIPS202/Implementations/Reference_Implementation/DARTS128/symmetric-shake.c', r'fips202|shake128|shake256'),
    'Facto-DSA': ('Implementations and Test_Vectors/Implementations/Reference_Implementation/Facto-DSA-128/SIG_AlgorithmInstance.c', r'auxfunc|sm3hash|pseudoXOF'),
}

def record(path: str, content: bytes, pattern: str) -> dict:
    return dict(path=path, sha256=hashlib.sha256(content).hexdigest(), source_lines=[dict(line=i, text=line.strip()) for i,line in enumerate(content.decode('utf-8', errors='replace').splitlines(), 1) if re.search(pattern, line)][:12])

def main() -> None:
    evidence = []
    for row in json.loads((HERE/'sources.json').read_text(encoding='utf-8')):
        stem = Path(row['archive']).stem
        item = dict(family=row['family'], archive=row['archive'], archive_sha256=row['archive_sha256'], source_url=row['source_url'], files=[])
        if stem in TARGETS:
            path, pattern = TARGETS[stem]
            with zipfile.ZipFile(ROOT/row['archive']) as z:
                item['files'].append(record(path, z.read(path), pattern))
                item['hash_source_paths'] = [n for n in z.namelist() if re.search(r'(^|/)(fips202|sha3|shake|hash_sm3|random_oracle|symmetric)[^/]*\.(c|h)$', n)]
        else:
            for path in sorted((HERE/'build/dove-inspection').rglob('SIG_AlgorithmInstance.c')):
                if 'Reference_Implementation' in path.parts:
                    item['files'].append(record(path.relative_to(HERE).as_posix(), path.read_bytes(), r'auxfunc|pseudoXOF'))
            item['nested_archive'] = 'Implementations/Digital_Signature-DOVE-x86-reference_implementation.rar'
            item['unpack_evidence'] = 'evidence/dove-unpack-windows.log'
        evidence.append(item)
    (HERE/'evidence/hash-path-inspection.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

if __name__ == '__main__':
    main()
