from pathlib import Path
import json, zipfile, hashlib
base=Path(__file__).resolve().parents[2]
items=json.loads((Path(__file__).parent/'sources.json').read_text(encoding='utf-8-sig'))
for item in items:
    archive=base/item['archive']
    actual_hash=hashlib.sha256(archive.read_bytes()).hexdigest()
    if item.get('archive_sha256') and item['archive_sha256'] != actual_hash: raise RuntimeError('Archive hash mismatch')
    item['archive_sha256']=actual_hash
    item['archive_size_bytes']=archive.stat().st_size
    dest=base/'upstream-top10/kem_second'/item['family']
    dest.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            p=Path(info.filename)
            if p.is_absolute() or '..' in p.parts or (info.external_attr>>16)&0o170000==0o120000: raise ValueError(info.filename)
        z.extractall(dest, members=[i for i in z.infolist() if 'Additional_Implementation' not in i.filename])
    item['upstream_root']=str(dest.relative_to(base))
    print(item['family'], item['archive_sha256'])
    for p in dest.rglob('*'):
        if p.is_file() and p.name.lower() in ['api.h','makefile','readme.md','readme.txt','cmakelists.txt']: print(p.relative_to(dest))
(Path(__file__).parent/'sources.json').write_text(json.dumps(items,indent=2)+'\n')



