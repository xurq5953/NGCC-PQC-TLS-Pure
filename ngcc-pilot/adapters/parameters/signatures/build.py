"""Reproduce the owned official signature-parameter builds from the repository entry point."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from native.ngcc.parameter_signatures import main

if __name__ == '__main__':
    main()
