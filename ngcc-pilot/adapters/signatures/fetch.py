"""Lock and fetch the first ten signatures in the saved official category page."""
from __future__ import annotations
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.parse
import zipfile

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
LOCKED = json.loads((HERE / 'sources.json').read_text(encoding='utf-8')) if (HERE / 'sources.json').exists() else []

def fetch(entry: dict) -> dict:
    file = entry['articleFiles'][0]
    url = 'https://www.niccs.org.cn' + urllib.parse.quote(file['filePath'], safe='/+')
    target = ROOT / 'downloads' / file['fileName']
    if not target.exists():
        subprocess.run(['curl', '--fail', '--location', '--silent', '--show-error', '--retry', '2', '--max-time', '180', url, '-o', str(target.with_suffix('.part'))], check=True)
        target.with_suffix('.part').rename(target)
    with target.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    known = next((row for row in LOCKED if row['archive'] == target.relative_to(ROOT).as_posix()), None)
    if known and digest != known['archive_sha256']:
        raise ValueError(f'Archive changed: {target}; refusing to replace the source lock')
    folder = ROOT / 'upstream-top10/signatures' / target.stem
    with zipfile.ZipFile(target) as archive:
        for item in archive.infolist():
            path = (folder / item.filename).resolve()
            if not path.is_relative_to(folder.resolve()) or ((item.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError(f'Unsafe archive entry: {item.filename}')
        if not folder.exists():
            # Windows ZIPs include long self-assessment filenames; preserve them.
            destination = '\\\\?\\' + str(folder.resolve()) if os.name == 'nt' else folder
            archive.extractall(destination)
        names = archive.namelist()
    row = dict(family=entry['title'], kind='signature', source_url=url, archive=target.relative_to(ROOT).as_posix(), archive_sha256=digest, archive_size_bytes=target.stat().st_size, upstream_root=folder.relative_to(ROOT).as_posix(), api_paths=[n for n in names if n.lower().endswith(('api.h', 'makefile', 'cmakelists.txt', 'readme.md', 'readme.txt'))])
    print(f"{row['family']}: {row['archive_size_bytes']} bytes", flush=True)
    return row

def main() -> None:
    # Parent listing has current attachment locations; category copy contains stale paths.
    html = (ROOT / 'official-list.html').read_text(encoding='utf-8')
    entries = json.loads(re.search(r'var articleList\s*=\s*(\[.*?\]);', html).group(1))[:10]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(fetch, entries))
    (HERE / 'sources.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

if __name__ == '__main__':
    main()
