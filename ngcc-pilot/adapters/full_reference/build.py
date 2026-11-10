"""Rebuild reviewed portable Reference C adapters and retain primitive evidence."""
from __future__ import annotations

import sys as _platform_sys
from pathlib import Path as _PlatformPath

_platform_sys.path.insert(0, str(_PlatformPath(__file__).resolve().parents[3]))


import argparse
import json
import sys
import zipfile
from pathlib import Path

from native import toolchain as subprocess

HERE = Path(__file__).resolve().parent
PILOT = HERE.parents[1]
sys.path.insert(0, str(PILOT))
import harness  # noqa: E402


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify_source(row: dict) -> None:
    archive = PILOT / row["archive"]
    if harness.digest(archive) != row["archive_sha256"]:
        raise RuntimeError("Official archive changed")
    prefix = row["reference_path"] + "/"
    target = PILOT / row["upstream_root"]
    with zipfile.ZipFile(archive) as zipped:
        for info in zipped.infolist():
            if info.is_dir() or not info.filename.startswith(prefix):
                continue
            path = target / info.filename
            if not path.resolve().is_relative_to(target.resolve()):
                raise RuntimeError("Unsafe archive member")
            data = zipped.read(info)
            if path.exists() and path.read_bytes() != data:
                raise RuntimeError(f"Official source differs: {info.filename}")
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one")
    args = parser.parse_args()
    if args.one:
        print("NGCC_RESULT=" + json.dumps(harness.primitive(json.loads(Path(args.one).read_text()))))
        return
    rows = json.loads((PILOT / "pilot.json").read_text())["algorithms"]
    rows = [row for row in rows if row["family"] in {"TRINE", "NEV", "NSS-HQC"}]
    results = []
    for row in rows:
        verify_source(row)
        row.pop("tls_plan", None)
        original_recipe = row["build_recipe"]
        row["build_recipe"] = "adapters/full_reference/build.py"
        command = [sys.executable, str(PILOT / original_recipe)]
        if row["family"] in {"NEV", "NSS-HQC"}:
            command += ["--algorithm", "nev" if row["family"] == "NEV" else "nss_hqc"]
        build = subprocess.run(command, cwd=PILOT, capture_output=True, text=True, timeout=180)
        evidence = {"build_command": command, "build_exit_code": build.returncode, "stdout": build.stdout, "stderr": build.stderr}
        row.update(build_status="pass" if build.returncode == 0 else "fail", primitive_status="not_run", tls_eligible=False)
        rowfile = HERE / "evidence" / (row["id"] + "-input.json")
        write(rowfile, row)
        if build.returncode == 0:
            try:
                proc = subprocess.run([sys.executable, str(Path(__file__)), "--one", str(rowfile)], capture_output=True, text=True, timeout=180)
                evidence.update(primitive_exit_code=proc.returncode, primitive_stdout=proc.stdout, primitive_stderr=proc.stderr)
                if proc.returncode == 0:
                    primitive = json.loads(proc.stdout.split("NGCC_RESULT=")[-1])
                    row.update({key: primitive[key] for key in ("sizes", "module_sha256", "primitive_status")})
                    row["descriptor_identity"] = primitive["identity"]
                    row["primitive_checks"] = primitive["checks"]
                    row["tls_eligible"] = primitive["tls_field_size_necessary_conditions"]
                    evidence["primitive"] = primitive
                else:
                    row.update(primitive_status="fail", blocked_code="upstream_primitive_failure", blocked_reason="官方 Reference 原语检查失败，保持算法核心不变。")
            except subprocess.TimeoutExpired:
                row.update(primitive_status="blocked", blocked_code="primitive_timeout", blocked_reason="Reference 原语检查超过 180 秒，未通过当前实验验收。")
        row["parameter_set"] = row["descriptor_identity"]["parameter_id"]
        row["nist_level"] = 1
        row["primitive_evidence"] = (HERE / "evidence" / (row["id"] + ".json")).relative_to(PILOT).as_posix()
        write(PILOT / row["primitive_evidence"], evidence)
        results.append(row)
        write(HERE / "result.json", results)
        print(row["id"], row["primitive_status"], flush=True)


if __name__ == "__main__":
    main()
