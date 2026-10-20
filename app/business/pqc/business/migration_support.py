"""Stage reviewed migrations in a project-private runtime directory.

The original framework owns app_system and 0001_initial. P06 adds only seven
business tables in 0002; no existing user, role, or permission table is altered.
This helper does not apply SQL and does not discover or reset any database.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from uuid import uuid4

PRIVATE_ROOT = Path("/home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c")
INITIAL = PRIVATE_ROOT / "framework/project/migrations/app_system/0001_initial.py"
INCREMENT = Path(__file__).parent / "migrations/0002_pqc_business.py"


def stage_migrations(runtime_directory: Path) -> str:
    """Return an importable app_system migration package under private runtime."""
    root = Path(runtime_directory)
    if root.is_symlink() or not root.is_dir() or root.resolve() != root or not root.is_relative_to(PRIVATE_ROOT):
        raise ValueError("Migration staging requires the project-private WSL directory")
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o777 != 0o700:
        raise ValueError("Migration staging requires owned mode 0700")
    if INITIAL.is_symlink() or not INITIAL.is_file():
        raise RuntimeError("P01 initial migration is unavailable; do not regenerate silently")
    name = "pqc_migrations_" + uuid4().hex
    parent = root / name
    app = parent / "app_system"
    parent.mkdir(mode=0o700)
    app.mkdir(mode=0o700)
    for path, content in (
        (parent / "__init__.py", b""),
        (app / "__init__.py", b""),
        (app / "0001_initial.py", INITIAL.read_bytes()),
        *((app / source.name, source.read_bytes()) for source in sorted(INCREMENT.parent.glob("[0-9][0-9][0-9][0-9]_*.py"))),
    ):
        with path.open("xb") as output:
            output.write(content)
        path.chmod(0o600)
    sys.path.insert(0, str(root))
    return name + ".app_system"
