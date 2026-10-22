"""Extract selected official source roots for audit, retaining original bytes."""

import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
ROOTS = {
    "Phoenix": "Implementations and Test_Vectors/Implementations/Reference_Implementation/Phoenix-SHAKE-128f",
    "Lore": "Implementations and Test_Vectors/Implementations/Reference_Implementation/Lore-SHAKE/Lore-L1",
    "DKEM": "Implementations/Reference_Implementation/DKEM-128",
    "QCTM": "Implementations/Reference_Implementation/QCTM128",
    "HARE": "Implementations and Test_Vectors/Implementations/Reference_Implementation/HARE-128",
    "QIMEN-PIKE": "Implementations/Implementations",
    "DTRU": "Implementations and Test_Vectors/Implementations/Reference_Implementation/DTRU-768",
    "Weaver": "Implementations/Reference_Implementation/WeaverKEM-128",
    "Scloud+": "Implementations and Test_Vectors/Implementations",
    "FLIT": "Implementations/Additional_Implementation/FLIT_FIPS202_REF128",
    "PolarLAC": "Implementations/Reference_Implementation/x86/POLARLAC-128",
    "MAMBA-Viper": "API_PKC/Native_Implementation/Reference_Implementation_KEM",
    "MAMBA-Frost": "API_PKC/Native_Implementation",
}


def extract(family: str) -> Path:
    prefix = ROOTS[family]
    target = HERE / "source" / family
    with zipfile.ZipFile(PILOT / "downloads" / f"{family}.zip") as archive:
        for info in archive.infolist():
            if info.is_dir() or not info.filename.startswith(prefix + "/"):
                continue
            path = target / info.filename[len(prefix) + 1 :]
            if not path.resolve().is_relative_to(target.resolve()):
                raise RuntimeError("Unsafe source path")
            data = archive.read(info)
            if path.exists() and path.read_bytes() != data:
                raise RuntimeError("Source changed: " + str(path))
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
    return target


if __name__ == "__main__":
    for family in sys.argv[1:] or ROOTS:
        extract(family)
