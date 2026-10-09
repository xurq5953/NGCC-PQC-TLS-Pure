"""Finite private log inspection: export only authentication exception classes."""
import json
import os
from pathlib import Path
import re
import stat

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(json.loads((ROOT / '.plan/environment.lock.json').read_text())['runtime_data_root'])
parent = DATA / 'tls-payments/application/logs/info'
names = ('ImmatureSignatureError', 'InvalidSignatureError', 'DecodeError', 'InvalidIssuedAtError', 'ExpiredSignatureError')
rows = []
for path in sorted(parent.glob('info_*.log'))[-2:]:
    if path.is_symlink() or path.resolve() != path or path.parent != parent:
        raise RuntimeError('Authentication diagnostic path refused')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o022:
            raise RuntimeError('Authentication diagnostic log ownership refused')
        private = (DATA / 'tls-payments/application').stat()
        if private.st_uid != os.getuid() or stat.S_IMODE(private.st_mode) != 0o700:
            raise RuntimeError('Authentication diagnostic private application boundary refused')
        stream.seek(max(0, info.st_size - 256 * 1024))
        text = stream.read(256 * 1024).decode('utf-8', errors='replace')
    for line in text.splitlines():
        if 'code=2100' not in line:
            continue
        timestamp = re.match(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', line)
        rows.append({'file': path.name, 'timestamp': timestamp.group(0) if timestamp else None,
                     'exception_classes': [name for name in names if name in line]})
value = {'read_only': True, 'private_log_text_exported': False, 'auth_failures': rows[-20:]}
(ROOT / '.plan/reviews/P07-current-auth-exception-diagnostic.json').write_text(json.dumps(value, indent=2)+'\n')
print(json.dumps(value))
