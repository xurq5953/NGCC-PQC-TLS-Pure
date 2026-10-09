"""Bounded, metadata-only catalog of the latest complete P07 formal run."""
import asyncio
import contextlib
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.runs import fixtures
from tools import planctl as ctl

SEEDS = {
    "P07-G01": (0x5070001,), "P07-G02": (0x5070002,),
    "P07-G03": (0x5070003,), "P07-G04": (0x5070004,),
    "P07-G05": tuple(range(0x5070501, 0x5070507)),
    "P07-G06": (0x5070006,), "P07-G07": (0x5070007,),
}
EXPECTED = {"P07-G01": 4, "P07-G02": 1, "P07-G03": 1, "P07-G04": 1,
            "P07-G05": 6, "P07-G06": 1, "P07-G07": 2}


async def inspect():
    evidence = json.loads((ROOT / ".plan/evidence/P07.json").read_text())
    assert evidence["status"] == "PASS" and len(evidence["gates"]) == 7
    assert {g["id"] for g in evidence["gates"]} == set(EXPECTED)
    hashes = {a["path"]: a["sha256"] for a in evidence["artifacts"]}
    assert len(hashes) == len(evidence["artifacts"])
    for gate in evidence["gates"]:
        path = ROOT / gate["log"]
        assert path.resolve().is_relative_to((ROOT / ".plan/evidence/raw/P07").resolve())
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == hashes[gate["log"]]
        report = json.loads(raw)
        assert gate["status"] == report["status"] == report["report"]["status"] == "PASS"
        assert gate["exit_code"] == report["exit_code"] == 0
        assert report["gate_id"] == report["report"]["gate_id"] == gate["id"]
        assert type(gate["assertions"]) is int and gate["assertions"] > 0
        assert report["report"]["assertions"] == gate["assertions"]
        assert report["report"]["skipped"] == 0 and report["report"]["failures"] == []
        assert report["command"] == gate["command"] and report["cwd"] == gate["cwd"]
    current = {}
    for plan in ctl.INDEX["plans"]:
        if plan["id"] not in {"P01", "P02", "P03", "P04", "P05", "P06", "P07"}:
            continue
        state, reasons = ctl.router.check_evidence(ROOT, plan, ctl.INDEX, current)
        assert state == "PASS", (plan["id"], reasons)
        current[plan["id"]] = {"status": state}
    evidence_digest = hashlib.sha256((ROOT / ".plan/evidence/P07.json").read_bytes()).hexdigest()
    settings, _, Tortoise = fixtures.configure_live_runtime()
    await fixtures.open_live_database(settings, Tortoise)
    from app.business.pqc.domain.models import Dataset, RunMetadata
    from app.business.pqc.orchestration import runtime_files, artifacts
    output = []
    try:
        for gate in evidence["gates"]:
            gate_id = gate["id"]
            assert gate_id in SEEDS and gate["status"] == "PASS"
            path = ROOT / gate["log"]
            assert path.resolve().is_relative_to((ROOT / ".plan/evidence/raw/P07").resolve())
            report = json.loads(path.read_text())
            assert report["gate_id"] == gate_id and report["report"]["skipped"] == 0
            start = datetime.fromisoformat(report["started_at"])
            end = datetime.fromisoformat(report["finished_at"])
            count = 0
            for seed in SEEDS[gate_id]:
                candidates = await Dataset.filter(seed=seed).order_by("-created_at").limit(17).values(
                    "dataset_id", "owner_id", "created_at", "dataset_digest")
                datasets = [d for d in candidates if start <= d["created_at"].astimezone(timezone.utc) <= end]
                assert len(datasets) == 1
                dataset = datasets[0]
                runs = await RunMetadata.filter(dataset_id=dataset["dataset_id"], owner_id=dataset["owner_id"]).limit(17).values(
                    "run_id", "dataset_id", "state", "config_snapshot", "result_snapshot", "created_at")
                assert 0 < len(runs) <= 4
                for run in runs:
                    assert start <= run["created_at"].astimezone(timezone.utc) <= end
                    run_id = str(run["run_id"])
                    root = runtime_files.run_directory(run_id)
                    metadata = []
                    for name in artifacts.PUBLIC_ARTIFACT_NAMES:
                        path = root / name
                        if path.exists():
                            raw = runtime_files.read(path)
                            metadata.append({"name": name, "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
                    result = run["result_snapshot"] or {}
                    config = run["config_snapshot"]
                    output.append({"gate_id": gate_id, "run_id": run_id,
                        "dataset_id": str(run["dataset_id"]), "dataset_digest": dataset["dataset_digest"],
                        "state": run["state"], "algorithm": config["algorithm"],
                        "tls_profile_id": config["tls_profile_id"], "packet_size": config["packet_size"],
                        "counts": result.get("counts"), "timings": result.get("timings"),
                        "accepted_throughput": result.get("accepted_throughput"),
                        "error_code": (result.get("error") or {}).get("error_code"),
                        "runtime_directory": str(root), "public_artifacts": metadata})
                    count += 1
            assert count == EXPECTED[gate_id]
        assert len(output) == 16 and len({r["run_id"] for r in output}) == 16
        assert {g: sum(r["gate_id"] == g for r in output) for g in EXPECTED} == EXPECTED
        assert hashlib.sha256((ROOT / ".plan/evidence/P07.json").read_bytes()).hexdigest() == evidence_digest
        assert ctl.router.snapshot_for_plan(ROOT, ctl.plan_for("P07"), ctl.INDEX) == evidence["source_snapshot"]
        assert all(ctl.router.sha_file(ROOT / f".plan/evidence/{dep}.json") == digest for dep, digest in evidence["dependency_evidence_sha256"].items())
        return {"formal_evidence": ".plan/evidence/P07.json", "tested_at": evidence["tested_at"],
                "formal_evidence_sha256": evidence_digest,
                "metadata_only": True, "no_mutation": True, "no_resend": True, "runs": output}
    finally:
        await Tortoise.close_connections()


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    catalog = asyncio.run(inspect())
(ROOT / ".plan/reviews/P07-current-formal-run-catalog.json").write_text(json.dumps(catalog, indent=2) + "\n")
print(json.dumps({"catalog": ".plan/reviews/P07-current-formal-run-catalog.json", "runs": len(catalog["runs"]), "metadata_only": True}))
