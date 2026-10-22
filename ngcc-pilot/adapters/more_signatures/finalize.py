"""Persist the inspected upstream outcomes for the full-catalogue registry owner."""

import json
import shutil

from build import HERE, PILOT, harness, write
from security_claims import apply_claim


def main() -> None:
    rows = []
    for input_file in sorted((HERE / "build").glob("*/input.json")):
        row = json.loads(input_file.read_text())
        apply_claim(row)
        primitive = json.loads((input_file.parent / "primitive.json").read_text())
        if primitive["exit_code"] == 0:
            result = primitive["primitive"]
            row.update(primitive_status="pass", tls_eligible=result["tls_field_size_necessary_conditions"], primitive_checks=result["checks"], blocked_reason=None)
        else:
            reason = "官方 Reference 原语检查失败，未修改算法核心。"
            if row["family"] == "SQIsign2D-push12":
                reason = "官方 Reference 密钥编码在 sqisign.c:439 触发互素性断言；未修改算法或关闭断言。"
            row.update(primitive_status="fail", tls_eligible=False, blocked_code="upstream_primitive_failure", blocked_reason=reason)
        if row["family"] == "shuttle":
            row["signature_length_mode"] = "variable"
        if harness.digest(PILOT / row["module"]) != row["module_sha256"]:
            raise RuntimeError("Artifact/record hash drift: " + row["id"])
        row["adapter_sha256"] = harness.digest(HERE / "adapter.c")
        row["rng_adapter_sha256"] = harness.digest(HERE / "os_random.c")
        for kind in ["build", "primitive"]:
            source = input_file.parent / f"{kind}.json"
            destination = HERE / "evidence" / f"{row['id']}-{kind}.json"
            destination.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, destination)
            row[f"{kind}_evidence"] = destination.relative_to(PILOT).as_posix()
        rows.append(row)
    write(HERE / "result.json", rows)
    print("; ".join(f"{row['family']}={row['primitive_status']}" for row in rows))


if __name__ == "__main__":
    main()
