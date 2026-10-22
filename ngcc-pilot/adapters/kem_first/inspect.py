from pathlib import Path
import json,zipfile,hashlib
root=Path(__file__).resolve().parents[2]
for item in json.loads((Path(__file__).parent/'sources.json').read_text(encoding='utf-8-sig')):
 archive=root/item['archive']
 assert hashlib.sha256(archive.read_bytes()).hexdigest()==item['archive_sha256']
 target=root/'upstream-top10'/'kem_first'/item['family']
 target.mkdir(parents=True,exist_ok=True)
 with zipfile.ZipFile(archive) as z:
  for i in z.infolist():
   if not (target/i.filename).resolve().is_relative_to(target.resolve()): raise RuntimeError(i.filename)
  z.extractall(target)
  print(item['family'])
  print('\n'.join(n for n in z.namelist() if n.endswith(('api.h','Makefile','CMakeLists.txt','README.md'))))
