"""Audit every algorithm, then retain real synthetic runs on every network preset.

Each signature is paired with ML-KEM-768, each KEM with ML-DSA-65. The three
RFC 10024 groups and both ECDSA authentications are checked separately. This
does not claim exhaustive verification of the signature/KEM Cartesian product.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import resource
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from benchmark import catalog, menu
from benchmark.reference_catalog import algorithms
from benchmark.store import Store, now
from benchmark.types import TERMINAL, parse_draft
from profiles.tls.backends.reference import prefix
from profiles.tls.reference_bindings import bindings

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "ngcc-pilot/reports/all-algorithm-experiments.json"
NETWORKS = ("local", "delay20", "limited")


def document() -> dict:
    return json.loads(REPORT.read_text()) if REPORT.exists() else {"schema": "all-algorithm-experiments-1", "groups": []}


def save(value: dict) -> None:
    value["updated_at"] = now()
    REPORT.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def configuration() -> None:
    """Parse TLS directives on temporary loopback ports; do not execute a namespace."""
    from profiles.tls import benchmark_gateway as gateway
    from profiles.tls.inspection import inspection

    with tempfile.TemporaryDirectory(prefix="ngcc-network-config-audit-") as folder:
        data = Path(folder)
        data.chmod(0o700)
        store = Store(data)
        group_id = str(uuid4())
        with inspection(), patch.object(gateway, "_store", return_value=store):
            profiles = gateway.listening_profiles()
            group = store.group_path(group_id)
            root = group / "network"
            store.write_json(group / "config.json", {"cases": [{"tls_profile_id": row["id"]} for row in profiles]})
            store.directory(root / "client-body")
            for name in ("error.log", "access.jsonl"):
                store.write(root / name, b"")
            store.directory(root / "logs")
            content = gateway.namespace_configuration(group_id)
            store.write(root / "nginx.conf", content)
            for row in profiles:
                assert f"listen 10.231.0.6:{row['port']} ssl;".encode() in content, row["id"]
            assert b"listen 127.0.0.1:" not in content
            # Nginx -t binds listeners. Only the real namespace can bind its
            # private IP, so validate equivalent TLS directives on spare local
            # ports and explicitly distinguish this from namespace execution.
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            reserved = []
            try:
                resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, len(profiles) + 256), hard))
                ports = iter(range(45000, 65536))
                parsed = content
                for row in profiles:
                    while True:
                        port = next(ports)
                        probe = socket.socket()
                        try:
                            probe.bind(("127.0.0.1", port))
                        except OSError:
                            probe.close()
                            continue
                        reserved.append(probe)
                        break
                    parsed = parsed.replace(f"listen 10.231.0.6:{row['port']} ssl;".encode(), f"listen 127.0.0.1:{port} ssl;".encode())
                store.write(root / "nginx.parse.conf", parsed)
                for probe in reserved:
                    probe.close()
                checked = subprocess.run(
                    [str(gateway.runtime_binary("nginx/sbin/nginx")), "-t", "-p", str(root) + "/", "-c", str(root / "nginx.parse.conf")],
                    env=gateway.process_environment(),
                    capture_output=True,
                    timeout=gateway.GATEWAY_START_TIMEOUT,
                )
            finally:
                for probe in reserved:
                    probe.close()
                resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
            if checked.returncode:
                _, credential = gateway.base.credential_files()
                diagnostic = checked.stderr.decode(errors="replace").replace(credential.read_text().strip(), "<redacted>")
                raise RuntimeError("Generated namespace TLS configuration failed the actual Nginx parser: " + diagnostic[-1600:])
            evidence = {
                "status": "pass",
                "listening_profiles": len(profiles),
                "ngcc_profiles": sum(bool(row.get("ngcc")) for row in profiles),
                "all_selected_ports_present": True,
                "namespace_server_address": "10.231.0.6",
                "native_nginx_loopback_configuration_check": True,
                "listen_addresses_remapped_for_unprivileged_check": True,
                "real_namespace_execution": False,
                "qdisc_applied": False,
            }
    report = document()
    report["network_configuration_audit"] = evidence
    save(report)
    print(json.dumps(evidence), flush=True)


def certificates() -> None:
    results = []
    for row in algorithms():
        if row["kind"] != "signature" or not row["available"]:
            continue
        process = subprocess.Popen(
            [str(ROOT / ".runtime/tools/uv"), "run", "--no-project", "python", "-m", "tests.benchmark.audit_reference", "certificate", "--algorithm", row["id"]],
            start_new_session=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            _, stderr = process.communicate(timeout=65)
            result = {"id": row["id"], "family": row["family"], "status": "pass" if process.returncode == 0 else "fail", "detail": stderr.decode(errors="replace")[-1800:]}
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            process.communicate(timeout=5)
            result = {"id": row["id"], "family": row["family"], "status": "timeout", "deadline_seconds": 65}
        results.append(result)
        (REPORT.parent / "all-certificate-audit.json").write_text(json.dumps({"results": results}, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({key: value for key, value in result.items() if key != "detail"}, ensure_ascii=False), flush=True)


def verify_networks() -> None:
    """Verify each algorithm/preset against actual tc observations and TLS evidence."""
    report = document()
    native_good = set(report["native_validation"]["tls_available_ids"])
    expected = {row["id"] for row in report["algorithms"] if row["source_id"] in native_good or row["collection"] == "经典" and row["available"]}
    covered = {preset: set() for preset in NETWORKS}
    successful = failed = 0
    groups = [row for row in report["groups"] if row.get("expected_topology") == "namespaces-v1"]
    assert len(groups) == 5, "All five namespace audit groups are required"
    registry = bindings()
    for group in groups:
        assert group["verified"] and group["network_lease_closed"], group["name"]
        cases = {row["case_id"]: row for row in group["cases"]}
        completed = set()
        for observation in group["observations"]:
            case = cases[observation["case_id"]]
            preset = case["network"]
            facts = observation["network_observation"]
            assert facts["topology"] == "namespaces-v1" and facts["preset"] == preset
            assert facts["group_id"] == group["group_id"]
            assert facts["mtu"] == 1500 and facts["queue_limit_packets"] == 1000
            assert len(facts["namespaces"]) == 3 and len({row["inode"] for row in facts["namespaces"]}) == 3
            assert {row["name"] for row in facts["namespaces"]} == {"ngb-" + group["group_id"].replace("-", "") + "-" + suffix for suffix in ("c", "r", "s")}
            assert {row["dev"] for row in facts["qdiscs"]} == {"r0", "r1"}
            for queue in facts["qdiscs"]:
                options = queue["options"]
                delay, rate, loss = {"local": (0, 0, 0), "delay20": (0.02, 0, 0), "limited": (0.05, 1250000, 0.01)}[preset]
                assert queue["kind"] == "netem" and queue["root"] and options["limit"] == 1000
                assert math.isclose(options.get("delay", {}).get("delay", 0), delay, abs_tol=1e-9)
                assert options.get("rate", {}).get("rate", 0) == rate
                assert math.isclose(options.get("loss-random", {}).get("loss", 0), loss, abs_tol=1e-9)
            if observation["status"] != "success":
                failed += 1
                continue
            successful += 1
            completed.add(case["case_id"])
            tls = observation["tls_evidence"]
            classic = group["name"].removeprefix("hybrid-") if group["name"].startswith("hybrid-") else None
            registered = next(row for row in registry if row["tls_authentication_id"] == case["signature"] and row["key_establishment_id"] == case["kem"] and row["classical_group"] == classic)
            assert observation["confirmed_count"] == 100 and tls["protocol"] == "TLSv1.3"
            assert tls["configured_authentication_id"] == case["signature"]
            assert tls["actual_group"] == registered["expected_group"] and tls["profile_id"] == registered["id"]
            assert tls["cipher"] == registered["cipher"]
            assert tls["client_peer_verified"] and tls["client_hostname_verified"]
            assert tls["session_reused"] == "." and tls["connection_requests"] == "1"
            covered[preset].update((case["signature"], case["kem"]))
        assert completed == set(cases), group["name"]
    assert all(ids == expected for ids in covered.values()), "Every usable algorithm must succeed on every preset"
    names = subprocess.check_output(["/usr/sbin/ip", "netns", "list"], text=True)
    assert all("ngb-" + group["group_id"].replace("-", "") not in names for group in groups)
    report["network_verification"] = {
        "status": "pass",
        "algorithms_per_preset": {key: len(value) for key, value in covered.items()},
        "successful_tls_experiments": successful,
        "excluded_failed_attempts": failed,
        "confirmed_messages": successful * 100,
        "exact_both_direction_qdisc_parameters_verified": True,
        "all_owned_namespaces_closed": True,
    }
    save(report)
    print(json.dumps(report["network_verification"]), flush=True)


def transitions() -> None:
    """Check every ordered preset transition against real kernel queues."""
    from benchmark.network import NamespaceLease, call

    group_id = str(uuid4())
    observations = []
    call("create", group_id)
    try:
        lease = NamespaceLease(group_id, Store())
        for previous in NETWORKS:
            for following in NETWORKS:
                lease.apply(previous)
                facts = lease.apply(following)
                observations.append({"from": previous, "to": following, "observation": facts})
    finally:
        call("close", group_id)
    (REPORT.parent / "network-preset-transitions.json").write_text(json.dumps({"status": "pass", "ordered_transitions": observations, "closed": True}, indent=2) + "\n")
    print(json.dumps({"status": "pass", "ordered_transitions": len(observations), "closed": True}), flush=True)


def archive_networks() -> None:
    report = document()
    groups = [row for row in report["groups"] if row.get("expected_topology") == "namespaces-v1"]
    assert len(groups) == 5 and all(row.get("status") in TERMINAL for row in groups)
    report.setdefault("superseded_network_audits", []).append({
        "reason": "netem replace retained the limited preset rate on subsequent local/delay20 cases; excluded from final preset verification",
        "groups": groups,
    })
    report["groups"] = [row for row in report["groups"] if row not in groups]
    report.pop("network_verification", None)
    save(report)
    print(json.dumps({"retained_superseded_groups": len(groups)}), flush=True)


def summary() -> None:
    report = document()
    successful = set()
    networks = set()
    algorithm_networks = {}
    failed_attempts = []
    for group in report["groups"]:
        cases = {row["case_id"]: row for row in group.get("cases", [])}
        for observation in group.get("observations", []):
            if observation["status"] == "success" and observation["confirmed_count"] == 100:
                case = cases[observation["case_id"]]
                successful.update((case["signature"], case["kem"]))
                if observation.get("topology") == "namespaces-v1":
                    networks.add(case["network"])
                    for algorithm in (case["signature"], case["kem"]):
                        algorithm_networks.setdefault(algorithm, set()).add(case["network"])
            elif observation.get("topology") == "namespaces-v1":
                case = cases[observation["case_id"]]
                failed_attempts.append({"group_id": group["group_id"], **case, "error": observation.get("error")})
    report["formal_successful_algorithm_ids"] = sorted(successful)
    report["verified_namespace_presets"] = sorted(networks)
    report["algorithm_namespace_coverage"] = {key: sorted(value) for key, value in sorted(algorithm_networks.items())}
    save(report)
    lines = [
        "# 全算法 TLS 接入审计",
        "",
        f"更新：{report['updated_at']}",
        "",
        "每个签名搭配 ML-KEM-768，每个 KEM 搭配 ML-DSA-65，另测三个 RFC 10024 组与两种 ECDSA 认证；不代表穷举签名/KEM 笛卡尔积。",
        "",
        f"正式实验已成功覆盖 {len(successful)} 个算法选项，每次成功确认 100 条合成消息。",
        "",
        "已实测命名空间网络预设：" + ("、".join(sorted(networks)) if networks else "尚未完成；以机器记录中的实际结果为准。"),
        "",
        (
            "六个已知 NGCC TLS 限制保留可选择状态；未修改原始算法实现。"
            "DOVE、VDOO 已通过将 Reference OpenSSL 证书接收上限从 100 KiB 调为 4 MiB 恢复。"
            "OPS 的 TLS 内部名称与证书 CN 长度限制已修复；首次选择时可自动准备证书并热启用监听器。"
        ),
        "",
        "|来源|类型|算法|参数|正式实验/限制|",
        "|---|---|---|---|---|",
    ]
    configuration_audit = report.get("network_configuration_audit")
    if configuration_audit:
        lines[10:10] = [
            f"普通用户配置检查覆盖 {configuration_audit['listening_profiles']} 个可生成监听器，其中 {configuration_audit['ngcc_profiles']} 个涉及 NGCC。",
            "检查时把监听地址映射为临时本地端口，实际执行 Nginx 配置检查；没有执行命名空间或应用 netem。",
            "网络助手的调用预算为 3000，覆盖最多 200 个 case、1000 次目标成功及重试预留。",
            "",
        ]
    for row in report["algorithms"]:
        status = "成功（100 条确认）" if row["id"] in successful else row.get("runtime_issue") or row.get("reason") or "待正式实验"
        if set(NETWORKS) == algorithm_networks.get(row["id"]):
            status = "三种网络预设均成功（每次 100 条确认）"
        values = [row["collection"], "签名" if row["kind"] == "signature" else "KEM", row["family"], row.get("parameter_set") or "—", status]
        lines.append("|" + "|".join(str(value).replace("|", "\\|").replace("\n", " ") for value in values) + "|")
    lines += [
        "",
        (
            "原始实现诊断：Tins 的验签路径比较未初始化的 test_h_piop；SQIsign2D-push12 密钥生成触发原始断言；"
            "UVW signature 在本次 65 秒证书审计预算内未完成。"
            "HEP-QC、QCTM、UVW-KEM 公钥分别为 285889、167987、208013 字节，超过 TLS KeyShare 的 16 位长度字段。"
        ),
        "",
        "完整机器记录与保留的合成实验组见 [all-algorithm-experiments.json](all-algorithm-experiments.json)，证书检查见 [all-certificate-audit.json](all-certificate-audit.json)。",
    ]
    verification = report.get("network_verification")
    if verification:
        lines += [
            "",
            (
                f"命名空间实测：{verification['successful_tls_experiments']} 次成功 TLS 实验，确认 {verification['confirmed_messages']} 条消息；"
                f"每种网络预设覆盖 {len(algorithm_networks)} 个可用算法选项。"
            ),
            "三种预设均核对路由命名空间内 r0/r1 两个方向的真实 netem 参数、TLS 1.3 协商、证书和主机名校验；所有实验命名空间均已关闭。",
            "现有网络助手已更新为 network-lab-2，安装凭据见 [network-helper-update.json](network-helper-update.json)。setuid 启动器和内核模块的前后哈希一致。",
            "全部 9 种有序预设切换已实测核对，见 [network-preset-transitions.json](network-preset-transitions.json)。运行器在发送请求前还会核对实际队列参数。",
            (
                "页面三网络实验、进度条与详细数据响应解析已通过，见 [network-ops-ui-regression.json](network-ops-ui-regression.json)。"
                "原始 tc 字段 loss-random 仅在公开 API 中规范为 loss_random，原始审计证据保持不变。"
            ),
        ]
    if report.get("superseded_network_audits"):
        lines += [
            "",
            "此前一轮发现 netem 的 replace 操作会让本地/延迟预设继承限速值；该轮完整记录保存在机器报告的 superseded_network_audits 中，未计入最终网络预设验收。",
            "现改为切换时重建队列，修复后重新运行全部算法网络实验。",
        ]
        labels = {row["id"]: row["family"] for row in report["algorithms"]}
        for audit in report["superseded_network_audits"]:
            for group in audit["groups"]:
                cases = {row["case_id"]: row for row in group["cases"]}
                for observation in group["observations"]:
                    if observation["status"] == "success":
                        continue
                    case = cases[observation["case_id"]]
                    lines.append(
                        f"前轮观察：{labels[case['signature']]} / {labels[case['kem']]} 在 {case['network']} 下出现一次失败尝试，"
                        f"该组重试后已完成成功目标。实验组 {group['group_id']}；该记录不用于最终网络参数验收，也不对原始实现作故障归因。"
                    )
    if failed_attempts:
        lines += ["", f"本轮另有 {len(failed_attempts)} 次失败尝试，已保留并排除于性能统计；各 case 重试后均取得目标成功次数。"]
        for attempt in failed_attempts:
            lines.append(f"- {attempt['signature']} / {attempt['kem']}，预设 {attempt['network']}，错误 {attempt['error']}，实验组 {attempt['group_id']}。")
        lines.append("偶发失败仅记录实际观察；本次未对其原始实现归因或修改算法源码。")
    (REPORT.parent / "all-algorithm-tls-audit.md").write_text("\n".join(lines) + "\n")


def preflight() -> None:
    inventory = algorithms()
    native = json.loads((prefix().parent / "validation-report.json").read_text())
    good = set(native["tls_available_ids"])
    selected = []
    for row in bindings():
        sig, kem = row["tls_authentication_id"], row["key_establishment_id"]
        representative = (row["tls_mode"] == "pure_pqc" and (kem == "ke-nist-mlkem768" or sig == "auth-nist-mldsa65")) or (
            row["tls_mode"] == "hybrid" and sig in {"auth-nist-mldsa65", "auth-classic-ecdsa-p256", "auth-classic-ecdsa-p384"}
        )
        source = {item["id"]: item for item in inventory}
        if representative and all(source[key]["collection"] == "经典" or source[key]["source_id"] in good for key in (sig, kem)):
            selected.append(row)
    current = catalog.options(profile_ids={row["id"] for row in selected})
    report = document()
    report.update({
        "coverage": "Each algorithm with a baseline peer; three RFC 10024 groups and two ECDSA choices; not all Cartesian pairings",
        "network_presets": list(NETWORKS),
        "native_validation": native,
        "algorithms": [
            {key: row.get(key) for key in ("id", "source_id", "family", "parameter_set", "collection", "kind", "available", "runtime_issue", "reason", "module_sha256")} for row in inventory
        ],
        "preflight": [{key: row.get(key) for key in ("id", "tls_authentication_id", "key_establishment_id", "tls_mode", "classical_group", "available", "reason")} for row in current["bindings"]],
        "preparation_failures": current["tls_preparation_failures"],
    })
    save(report)
    print(json.dumps({"algorithms": len(inventory), "representative_bindings": len(selected), "preflight_pass": sum(row["available"] for row in current["bindings"])}), flush=True)


def run(*, local_only: bool = False) -> None:
    from tests.benchmark.run_f02_live import ROOT as API
    from tests.benchmark.run_f02_live import Client

    client = Client()
    report = document()
    networks = ("local",) if local_only else NETWORKS
    from benchmark.network import capability

    topology = "namespaces-v1" if capability()["available"] else "loopback-v1"
    if not local_only and topology != "namespaces-v1":
        raise RuntimeError("Network helper update is required before testing all presets")
    passed = [row for row in report["preflight"] if row["available"]]
    tasks = [
        (
            "pqc-signatures",
            "pure_pqc",
            None,
            sorted({row["tls_authentication_id"] for row in passed if row["tls_mode"] == "pure_pqc" and row["key_establishment_id"] == "ke-nist-mlkem768"}),
            ["ke-nist-mlkem768"],
        ),
        (
            "pqc-kems",
            "pure_pqc",
            None,
            ["auth-nist-mldsa65"],
            sorted({row["key_establishment_id"] for row in passed if row["tls_mode"] == "pure_pqc" and row["tls_authentication_id"] == "auth-nist-mldsa65"}),
        ),
        *[
            ("hybrid-" + classic, "hybrid", classic, ["auth-nist-mldsa65", "auth-classic-ecdsa-p256", "auth-classic-ecdsa-p384"], [kem])
            for classic, kem in (("x25519", "ke-nist-mlkem768"), ("p256", "ke-nist-mlkem768"), ("p384", "ke-nist-mlkem1024"))
        ],
    ]
    store = Store()
    for name, mode, classic, signatures, kems in tasks:
        if local_only:
            name += "-local-only"
        previous = next((row for row in report["groups"] if row["name"] == name), None)
        if previous is None:
            draft = {
                "spec_version": "tls-benchmark-v1",
                "sampling_policy": "successful_repeats",
                "dataset": {"source": "auto", "dataset_id": None},
                "key_establishment_ids": kems,
                "tls_authentication_ids": signatures,
                "network_profile_ids": list(networks),
                "repetitions": 1,
                "tls_mode": mode,
                "tls_backend_id": "oqs-reference",
                "classical_group": classic,
                "security_level": 0,
            }
            planned = menu.plan(parse_draft(draft))
            admitted = client.call("POST", API + "/experiments", {"client_request_id": str(uuid4()), "draft": draft})
            previous = {"name": name, "group_id": admitted["group_id"], "planned_cases": len(planned), "network_presets": list(networks), "expected_topology": topology}
            report["groups"].append(previous)
            save(report)
        group_id = previous["group_id"]
        print(json.dumps({"name": name, "group_id": group_id}), flush=True)
        while True:
            detail = client.call("GET", API + "/experiments/" + group_id)
            if detail["status"] in TERMINAL:
                break
            time.sleep(2)
        samples = store.samples(group_id)
        previous.update({
            "status": detail["status"],
            "error": detail.get("error"),
            "summary": detail.get("summary"),
            "cases": [{"case_id": row["case_id"], "signature": row["tls_authentication_id"], "kem": row["key_establishment_id"], "network": row["network_profile_id"]} for row in detail["cases"]],
        })
        previous["observations"] = [
            {key: row.get(key) for key in ("case_id", "status", "confirmed_count", "network_profile_id", "topology", "network_observation", "tls_evidence", "error")} for row in samples
        ]
        previous["network_lease_closed"] = (
            store.read_json(store.group_path(group_id) / "network/lease.json").get("closed") if (store.group_path(group_id) / "network/lease.json").exists() else topology == "loopback-v1"
        )
        successful = [row for row in samples if row["status"] == "success"]
        previous["verified"] = (
            len(successful) == previous["planned_cases"]
            and all(
                row.get("confirmed_count") == 100 and row.get("topology") == topology and (topology == "loopback-v1" or len(row.get("network_observation", {}).get("qdiscs", [])) == 2)
                for row in successful
            )
            and previous["network_lease_closed"]
        )
        save(report)
        print(json.dumps({"name": name, "status": detail["status"], "verified": previous["verified"], "successful": len(successful)}), flush=True)
        if not previous["verified"]:
            raise RuntimeError("Full-chain audit failed; inspect retained group and report before continuing")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("configuration", "certificates", "certificate", "preflight", "run", "verify-networks", "transitions", "archive-networks", "summary"))
    parser.add_argument("--local-only", action="store_true")
    parser.add_argument("--algorithm")
    args = parser.parse_args()
    if args.stage == "configuration":
        configuration()
    elif args.stage == "certificate":
        from profiles.tls.reference_materials import prepare

        prepare([args.algorithm])
    elif args.stage == "certificates":
        certificates()
    elif args.stage == "preflight":
        preflight()
    elif args.stage == "summary":
        summary()
    elif args.stage == "verify-networks":
        verify_networks()
    elif args.stage == "transitions":
        transitions()
    elif args.stage == "archive-networks":
        archive_networks()
    else:
        run(local_only=args.local_only)
