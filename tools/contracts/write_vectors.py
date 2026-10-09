"""Independent specification construction (int.to_bytes), not encoder output."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def vector(name, records):
    records = sorted(records, key=lambda r: r["payment_id"].encode("ascii"))
    def length_prefixed(text):
        raw = text.encode("utf-8")
        return len(raw).to_bytes(4, "big") + raw
    def record_bytes(record):
        return (length_prefixed(record["payment_id"]) + length_prefixed(record["payer_id"]) + length_prefixed(record["payee_id"])
                + record["amount_fen"].to_bytes(8, "big") + length_prefixed("CNY") + length_prefixed(record["purpose"]))
    dataset = b"PQFIN-DATASET-V1\x00" + len(records).to_bytes(4, "big") + b"".join(record_bytes(r) for r in records)
    context = {"run_id": "11111111-1111-4111-8111-111111111111", "dataset_id": "22222222-2222-4222-8222-222222222222",
               "dataset_digest": hashlib.sha256(dataset).hexdigest(), "algorithm_id": "ecdsa", "parameter_set_id": "p256-sha256",
               "key_id": "test-key-01", "tls_profile_id": "tls-classical-v1"}
    segments = [("domain", b"PQFIN-PAY-V1\x00", 0)] + [(k, length_prefixed(v), len(v.encode("utf-8"))) for k, v in context.items()]
    selected = records[0]
    segments += [(k, length_prefixed(selected[k]), len(selected[k].encode("utf-8"))) for k in ("payment_id", "payer_id", "payee_id")]
    segments += [("amount_fen", selected["amount_fen"].to_bytes(8, "big"), 8)]
    segments += [(k, length_prefixed(selected[k]), len(selected[k].encode("utf-8"))) for k in ("currency", "purpose")]
    payload = b"".join(data for _, data, _ in segments)
    offset = 0
    layout = []
    for field, data, utf8_length in segments:
        layout.append({"field": field, "offset": offset, "length": len(data), "utf8_byte_length": utf8_length, "hex": data.hex()})
        offset += len(data)
    output = ROOT / "contracts/v1/vectors" / name
    output.mkdir(parents=True, exist_ok=True)
    metadata = {"schema_version": "1.0.0", "source": "independent B05 specification construction; no signature success claim",
                "context": context, "items": records, "selected_payment": selected,
                "dataset": {"length": len(dataset), "sha256": hashlib.sha256(dataset).hexdigest(), "hex": dataset.hex()},
                "payload": {"length": len(payload), "sha256": hashlib.sha256(payload).hexdigest(), "hex": payload.hex(), "segments": layout}}
    (output / "fields.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "payload.hex").write_text(payload.hex() + "\n", encoding="ascii")
    (output / "payload.bin").write_bytes(payload)
    (output / "dataset.bin").write_bytes(dataset)


if __name__ == "__main__":
    vector("ascii", [{"payment_id": "pay-0001", "payer_id": "enterprise-test", "payee_id": "recipient-test", "amount_fen": 12345, "currency": "CNY", "purpose": "Test invoice A"}])
    vector("chinese", [{"payment_id": "pay-0002", "payer_id": "enterprise-test", "payee_id": "recipient-2", "amount_fen": 200, "currency": "CNY", "purpose": "第二笔测试"},
                       {"payment_id": "pay-0001", "payer_id": "enterprise-test", "payee_id": "recipient-1", "amount_fen": 10001, "currency": "CNY", "purpose": "测试付款用途"}])
