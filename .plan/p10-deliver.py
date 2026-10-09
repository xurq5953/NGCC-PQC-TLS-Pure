"""Write a root handoff only from the runner's completed P10 evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8-sig"))


def main() -> None:
    evidence = load(".plan/evidence/P10.json")
    assert evidence["status"] == "PASS"
    gates = evidence["gates"]
    assert len(gates) == 6
    assert {item["id"] for item in gates} == {f"P10-G0{i}" for i in range(1, 7)}
    assert all(item["status"] == "PASS" and item["exit_code"] == 0 and item["assertions"] > 0 for item in gates)
    predecessors = [load(f".plan/evidence/P{number:02d}.json") for number in range(1, 10)]
    assert all(item["status"] == "PASS" for item in predecessors)
    artifacts = {item["path"]: item["sha256"] for item in evidence["artifacts"]}
    bundle = next(path for path in artifacts if path.endswith("P10-G06-offline-package.tar.gz"))
    inventory = next(path for path in artifacts if path.endswith("P10-G06-package-inventory.json"))
    assert hashlib.sha256((ROOT / bundle).read_bytes()).hexdigest() == artifacts[bundle]
    assert hashlib.sha256((ROOT / inventory).read_bytes()).hexdigest() == artifacts[inventory]
    rows = "\n".join(f"|{item['id']}|{item['status']}|{item['assertions']}|{item['log']}|" for item in gates)
    count = sum(item["assertions"] for item in gates)
    project_rows = "\n".join(f"|{item['plan_id']}|{item['status']}|{sum(gate['assertions'] for gate in item['gates'])}|.plan/evidence/{item['plan_id']}.json|" for item in [*predecessors, evidence])
    project_count = sum(gate["assertions"] for item in [*predecessors, evidence] for gate in item["gates"])
    text = f"""# P10 execution handoff

Bound repository: C:/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS.
Runtime repository: /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS; Ubuntu-24.04 WSL.

Actual complete acceptance: {evidence['tested_at']}; six mandatory gates PASS, {count} assertions. The runner rejects skipped requirements and zero-assertion gates. Evidence: .plan/evidence/P10.json; source snapshot and dependency hashes are recorded there. No manual PASS was written.

Production scope: deploy/phase1 and docs/phase1. Release modules provide fixed profile provisioning, prepared local frontend assets, lifecycle ownership, start/stop/health/reset, isolated network namespace demo, browser observations, fixed public source/runtime inventories and archive checks. File inventory: deploy/phase1/source-files.json and deploy/phase1/runtime-files.json. No predecessor production scope was changed by the final platform fixes.

Executed through the fixed .plan/wsl-run.py bridge: p10 prepare-assets, provision-main, provision-clean, fmt, prepare-package, verify P10. Explicit preparation was separate from mandatory gates; no implicit install/build/migration occurs during normal start or formal packaging. No extra unit suite or unchanged predecessor gate suite was added.

|Gate|Result|Assertions|Raw report|
|---|---|---:|---|
{rows}

All first-stage Plan evidence ({project_count} recorded assertions across the ten current runs):

|Plan|Recorded result|Assertions|Evidence|
|---|---|---:|---|
{project_rows}

G01 checks current P01–P09 evidence, source, artifact and dependency digests. G02 checks real classical/hybrid health Runs, authenticated cancellation, stop/restart and unchanged history. G03 observes one 100-item controlled tamper Run (99 accepted, one rejected) plus classical/hybrid 1000-item Runs through the real TLS/C/acceptance path in a loopback-only project namespace; G04 audits those same results, technical details, screenshots and repeated GET fingerprints without recomputing 2100 items. G05 executes guarded reset and verifies foreign data/evidence and original listener identities are preserved. G06 verifies actual licenses, source closure, content scans, fixed runtime digests and archive modes.

Archive: {bundle}
Archive SHA-256: {artifacts[bundle]}
Inventory: {inventory}
Strict Linux originals are under tls-payments/p10-evidence/<run-id>/ (0700 directories, 0600 files). Sanitized repository mirrors have byte-identical SHA-256; Windows drvfs mode bits are not used as private-permission proof. G04 reopens the private G03 original before trusting the mirror. reset preserves evidence originals.

Failed attempts are retained under .plan/evidence/raw/P10/. Root-generated superseded manifests are retained under .plan/prep/p10-manifests-superseded/. Independent GPT-6-luna xhigh reviews and root repairs: .plan/reviews/P10-platform-integration.json, P10-startup-correction.json, P10-health-contract-review.json, P10-lifecycle-final-adapter-audit.json and P10-user-steps-audit.json. P10-startup-correction explicitly supersedes the earlier incorrect assumption that the direct Granian master shares its ASGI worker's cwd. Actual normal start/stop and locked Nginx config checks were used for the targeted fix. The obsolete namespace marker and 15 finished native task directories were archived with content and identities preserved; records are .plan/changes/P10-obsolete-namespace-marker.json and P10-native-recovery-completed.json. A fixed bounded root proc reader reports identity and reference booleans only; .plan/reviews/P10-closed-env-proc-proof.json records the actual ordinary-user closed-environment observation. Unknown or private references still block reset. Review tasks covered lifecycle/namespace response contracts, source and credential closure, private evidence identity, and operator commands. Available execution concurrency was root plus three agents; slots were reused.

Cross-user-namespace startup was checked with finite targeted metadata probes before the final full run: .plan/reviews/P10-cross-userns-parent-binding-proof.json and P10-isolated-launch-caps-proof.json. The full parent identity is verified by the host controller before launch, report acceptance and marker release; the isolated child binds kernel PPID plus readable live identity fields to that private marker. UID remains 1000; keep-caps enables only the isolated namespace's loopback setup. Failed bootstrap artifacts were preserved with hashes and file identities; .plan/changes/P10-current-namespace-recovery.json and P10-bootstrap2-namespace-recovery.json. The earlier browser failure occurred after one synthetic Dataset but before any Run; the driver now targets Naive's actual checkbox role and visible accessible name, and waits for the tamper Run terminal before unchecking. Private Redis shutdown now uses its full identity sampled after authenticated readiness, retaining strict command checks despite the known startup title change. .plan/reviews/P10-browser-redis-correction.json records these root fixes and independent review. .plan/changes/P10-browser-namespace-recovery.json records exact pidfd stop, retained pre-stop bytes, archived failed attempt and unchanged original five listener identities; P10-browser-dataset-recovery.json records cleanup through the guarded clean-profile reset.

Finite startup diagnosis (.plan/reviews/P10-finite-startup-proofs.json) observed authenticated Redis start/strict stop and actual isolated clean API/worker/TLS startup; it deliberately ended before calling the browser demo. These observations do not substitute for G03. Failed cleaned child reports now remain private, including safe exception class/file/function/line without text or locals. The earlier 20261003T202431-847ec55b683e failure remains unresolved historically because its child report was removed by the previous cleanup path; the final full run supplies current acceptance.

The 20261003T204914-ce2f9eb9190d browser attempt completed all 2100 synthetic item results but exhausted the existing per-IP Guard request budget while hydrating history. Its G05 passed and cleaned three owned Runs and two owned Datasets. The final browser driver serializes unchanged same-origin API dispatches at 900ms, initializes the result object before recording historical details, and waits for bounded real request quiescence before history transitions and repeat-refresh DOM checks. Terminal refreshes observe their actual GET /runs/<id>/result endpoint; the former summary-endpoint expectation did not match the terminal UI. Exact repeated technical DOM and result/Acceptance/Attempt fingerprints remain required. No Guard settings, response mocks, error assertions, repeated-GET requirements or hard deadlines were relaxed. Independent reviews and targeted locked-Node syntax/P10 static checks are recorded in .plan/reviews/P10-browser-budget-correction.json; actual acceptance still comes from the final six gates. The 20261003T212113-e1c73b621dac runner was deliberately interrupted during read-only G01 before any service or business action, after independent review identified that endpoint mismatch; .plan/reviews/P10-unstarted-verify-interruption.json records the exact owned-process cleanup and retained empty attempt directory.

The 20261003T212920-c55b70bc6560 create browser phase passed 28 real DOM/control assertions with zero recorded errors, but its subsequent persisted-data adapter called a nonexistent runtime_files.experiment API. The one-line final repair uses the existing runtime_files.policy bounded private-file reader and preserves the exact fault-plan and all immutability checks. Three independent narrow reviews found no other definite ORM, projection or browser-shape mismatch. See .plan/reviews/P10-runtime-policy-correction.json. Failed synthetic rows were reset by that attempt's passing G05 before the final rerun; its browser observation is retained as diagnosis, not substituted for the final G03/G04. The final root closure record is .plan/reviews/P10-final-integration.json.

The 20261003T215421-cfe5617b03c7 G03 passed its real isolated demo and saved-history checks. Its G04 independent audit hit old retained create-only failure directories before selecting the requested browser attempt. The final adapter validates every bounded directory's safety metadata, reads only the exact G03 browser attempt, requires the two exact repeated historical IDs while independently auditing all three persisted Runs, and passes its one absolute RAW deadline to the reader. Independent read-only audit has a 120-second child bound and 110-second internal deadline; all native Run/TLS budgets and required outcomes remain intact. .plan/reviews/P10-independent-audit-correction.json records the actual failure and narrow independent reviews. These historical passing subsets do not replace the final complete six-gate evidence.

The 20261003T222548-29a108ab0a39 browser create phase failed only its outstanding-request assertion after three Runs were observed. Its sole maximum of two was on the events interface, counted from page request creation before the existing dispatch queue; those bytes alone cannot establish real network overlap. The final observer keeps queued requests in idle waits, starts interface outstanding counts at actual route dispatch, and clears dispatched requests independently and idempotently on completion or failure. The same <=1 limit still rejects real overlap, with unchanged pacing, response checks and demo outcomes. Narrow independent review and locked-Node syntax checks are recorded in .plan/reviews/P10-browser-dispatch-count-correction.json. Its passing G05 cleaned the owned failed demo before the final complete run.

The 20261003T225154-3577ee26b065 isolated demo stopped before any namespace or browser action because its initial RAW deadline check subtracted two floats and required exactly 3400. A bounded read-only sample reproduced 3399.9999999999854 despite the unchanged fixed addition. The final check validates finite future values and the identical fixed addition; the 3400-second case, 3100-second child and every downstream cutoff remain unchanged. Its G05 correctly failed the required three-Run/two-Dataset deletion count because no demo had been created. .plan/reviews/P10-raw-deadline-correction.json records the diagnosis and narrow independent review; no tolerance or timeout budget was increased.

Local entry: http://127.0.0.1:19528. In the bound WSL repository run ./.runtime/tools/just --justfile deploy/phase1/Justfile start-demo, health-check, status or stop-demo. reset-demo requires an active manager and explicit --yes-test-data. Local random main login credentials remain in the mode-0600 application-p10-main/actor.json below the bound tls-payments runtime; they are not included in this handoff or archive. See docs/phase1/OPERATIONS.md.

Known limits: synthetic instruction acceptance only; no real funds, bank accounting or Blnk. Hybrid TLS uses X25519MLKEM768 key establishment with classical ECDSA authentication. Unobserved facts remain UNKNOWN/null. Only the frozen local WSL runtime and evidenced algorithm implementations are supported; new hardware/CPU/P99/FPGA/HSM, from-zero offline compilation and new-machine portability remain unverified. Legal local Windows font bytes are referenced but excluded from the archive. The archive depends on prepared Python/venv/Redis/browser caches and locally generated secrets/keys.

Next executable first-stage Plan: none after the final read-only route confirms all P01–P10 current PASS. Second-stage scope requires a separate project decision. Owned P10/measurement claims are released only after this handoff is written; final route evidence is .plan/reviews/P10-final-route.json. Source is uncommitted; no Git push occurred.
"""
    (ROOT / ".plan/handoffs/P10.md").write_text(text, encoding="utf-8", newline="\n")
    print(json.dumps({"handoff": ".plan/handoffs/P10.md", "assertions": count, "bundle": bundle, "sha256": artifacts[bundle]}))


if __name__ == "__main__":
    main()
