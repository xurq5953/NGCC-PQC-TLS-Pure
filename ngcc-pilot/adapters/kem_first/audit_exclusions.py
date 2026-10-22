"""Recheck excluded official source paths without modifying algorithm code."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCES = json.loads((HERE/'sources.json').read_text(encoding='utf-8-sig'))
PATTERN = re.compile(r'ICCS|pseudoXOF\s*\(|pseudohash\s*\(|sm3hash\s*\(|sk\s*-\s*SEED_BYTES|cmov\(buf,')
PATHS = {
 'Aigis-Enc+': ['Implementations/Reference_Implementation/Aigis-Enc+-I/kem.c'],
 'Amoeba': ['Implementations/Reference_Implementation/Amoeba-576/src/backend/ccakem.c', 'Implementations/Reference_Implementation/Amoeba-576/src/symmetric/auxfunc.c'],
 'BAG-Loong': ['Implementations/Reference_Implementation/Loong-Block-ms-128/src/loong_hash.c', 'Implementations/Reference_Implementation/Loong-Block-ms-128/src/loong_xof_reader.c', 'Implementations/Reference_Implementation/Loong-Block-ms-128/lib/api_pkc/auxfunc.c'],
 'BAG-Piglet': ['Implementations/Reference_Implementation/bag_piglet128/src/common/ccakem.c', 'Implementations/Reference_Implementation/bag_piglet128/src/scheme/bag_piglet.c', 'Implementations/Reference_Implementation/bag_piglet128/lib/api_pkc/auxfunc.c'],
}

def main() -> None:
    results = []
    for item in SOURCES[:4]:
        archive = ROOT/item['archive']
        if hashlib.sha256(archive.read_bytes()).hexdigest() != item['archive_sha256']:
            raise RuntimeError('Archive hash mismatch')
        records = []
        with zipfile.ZipFile(archive) as z:
            for path in PATHS[item['family']]:
                data = z.read(path)
                lines = data.decode('utf-8', errors='replace').splitlines()
                records.append({'path': path, 'sha256': hashlib.sha256(data).hexdigest(),
                                'matches': [{'line': n, 'text': line.strip()} for n,line in enumerate(lines,1) if PATTERN.search(line)]})
            # Inventory distinguishes real hash implementations from misleading ffi names.
            impl = [name for name in z.namelist() if name.endswith(('.c','.h'))]
            hash_files = [name for name in impl if re.search(r'(sha3|shake|fips202)', Path(name).name, re.I)]
        results.append({'family':item['family'], 'archive_sha256':item['archive_sha256'],
                        'evidence':records, 'sha3_shake_filename_inventory':hash_files,
                        'action':'blocked; no algorithm repair or substitute hash performed'})
    (HERE/'excluded-evidence.json').write_text(json.dumps(results,indent=2,ensure_ascii=False)+'\n')
    print('Verified four excluded official packages and recorded exact source lines.')

if __name__ == '__main__':
    main()
