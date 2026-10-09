from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from profiles.tls import gateway


def _valid_event(request_id: str = "0123456789abcdef0123456789abcdef") -> dict[str, str]:
    return {
        "nginx_request_id": request_id,
        "profile_id": "tls-hybrid-v1",
        "protocol": "TLSv1.3",
        "group": "0x11EC",
        "cipher": "TLS_AES_128_GCM_SHA256",
        "connection_id": "17",
        "connection_requests": "1",
        "session_reused": ".",
        "early_data": "0",
        "status": "200",
        "upstream_status": "200",
        "run_id": "11111111-1111-4111-8111-111111111111",
        "packet_id": "33333333-3333-4333-8333-333333333333",
        "client_request_id": "44444444-4444-4444-8444-444444444444",
    }


def test_profiles_are_frozen_schema_values_and_urls_are_fixed() -> None:
    classical = gateway.resolve_profile("tls-classical-v1")
    hybrid = gateway.resolve_profile("tls-hybrid-v1")

    assert classical["expected_group"] == "X25519"
    assert hybrid["expected_group"] == "X25519MLKEM768"
    assert classical["connection_policy"] == hybrid["connection_policy"] == "fresh_per_packet"
    assert gateway.endpoint_url("tls-classical-v1") == ("https://localhost:20443/api/pqc/v1/bank/verify-packet")
    assert gateway.endpoint_url("tls-hybrid-v1", "packets") == ("https://localhost:21443/api/pqc/v1/bank/packets")
    with pytest.raises(ValueError):
        gateway.endpoint_url("tls-classical-v1", "https://attacker.invalid/")
    with pytest.raises(ValueError):
        gateway.endpoint_url("tls-unknown-v1")


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        ("X25519", "X25519"),
        ("0x001D", "X25519"),
        ("X25519MLKEM768", "X25519MLKEM768"),
        ("0x11ec", "X25519MLKEM768"),
    ],
)
def test_negotiated_group_maps_only_frozen_values(reported: str, expected: str) -> None:
    assert gateway._normal_group(reported) == expected


@pytest.mark.parametrize("reported", ["", "0x9999", "X25519,X448", None, ["X25519"]])
def test_negotiated_group_rejects_missing_unknown_and_list_values(reported: object) -> None:
    with pytest.raises(ValueError):
        gateway._normal_group(reported)


def test_access_event_validates_actual_tls_and_upstream_identity() -> None:
    event = gateway._validate_access_event(_valid_event())
    assert event["group"] == "X25519MLKEM768"
    assert event["run_id"] == "11111111-1111-4111-8111-111111111111"

    wrong_group = _valid_event()
    wrong_group["group"] = "X25519"
    with pytest.raises(ValueError, match="does not match"):
        gateway._validate_access_event(wrong_group)

    missing_correlation = _valid_event()
    missing_correlation["packet_id"] = ""
    with pytest.raises(ValueError, match="upstream UUID"):
        gateway._validate_access_event(missing_correlation)

    duplicate_field_shape = _valid_event()
    duplicate_field_shape["authorization"] = "must-not-be-logged"
    with pytest.raises(ValueError, match="field set"):
        gateway._validate_access_event(duplicate_field_shape)


def test_access_event_reader_preserves_exact_line_and_requires_one_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_root = tmp_path / "data"
    runtime = data_root / "tls-payments"
    runtime.mkdir(parents=True)
    os.chmod(data_root, 0o700)
    os.chmod(runtime, 0o700)
    monkeypatch.setattr(gateway, "RUNTIME", runtime)
    monkeypatch.setattr(
        gateway,
        "_environment",
        lambda: ({"runtime_data_root": str(data_root)}, {}, {}),
    )
    raw_line = (json.dumps(_valid_event(), separators=(",", ":")) + "\n").encode("utf-8")
    access_log = runtime / "access.jsonl"
    access_log.write_bytes(raw_line)
    os.chmod(access_log, 0o600)

    event = gateway.read_access_event("0123456789abcdef0123456789abcdef")
    assert event["raw_line"].encode("utf-8") == raw_line
    assert event["line_sha256"] == hashlib.sha256(raw_line).hexdigest()

    access_log.write_bytes(raw_line + raw_line)
    with pytest.raises(ValueError, match="more than one"):
        gateway.read_access_event("0123456789abcdef0123456789abcdef")


def test_credentials_are_distinct_private_files_and_return_only_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_root = tmp_path / "private"
    data_root.mkdir(mode=0o700)
    os.chmod(data_root, 0o700)
    runtime = data_root / "tls-payments"
    monkeypatch.setattr(gateway, "RUNTIME", runtime)
    monkeypatch.setattr(
        gateway,
        "_environment",
        lambda: ({"runtime_data_root": str(data_root)}, {}, {}),
    )

    client_path, internal_path, client_token, internal_token = gateway._ensure_credentials()
    assert client_path != internal_path
    assert client_token != internal_token
    assert client_path.read_text(encoding="ascii") == f"Authorization: Bearer {client_token}\n"
    assert internal_path.read_text(encoding="ascii") == internal_token
    assert client_path.stat().st_mode & 0o777 == 0o600
    assert internal_path.stat().st_mode & 0o777 == 0o600
    assert gateway.credential_files() == (client_path, internal_path)


def test_nginx_template_has_a_closed_request_header_allowlist_and_safe_logs() -> None:
    config = gateway._nginx_template("a" * 64)
    # The frozen Nginx has no PCRE: map keys must use its case-insensitive
    # literal lookup, never regex syntax that becomes an unmatched literal.
    assert "~*" not in config
    for value in ("X25519 X25519;", "0x001D X25519;", "X25519MLKEM768 X25519MLKEM768;", "0x11EC X25519MLKEM768;"):
        assert value in config
    assert config.count("proxy_pass_request_headers off;") == 4
    assert config.count("proxy_pass http://pqfin_bank_private;") == 4
    for required in (
        "Authorization $http_authorization",
        'X-PQFIN-Internal-Token "' + "a" * 64 + '"',
        "X-PQFIN-Request-ID $request_id",
        "X-PQFIN-TLS-Profile $pqfin_profile",
        "X-PQFIN-TLS-Version $ssl_protocol",
        "X-PQFIN-TLS-Group $pqfin_group",
        "X-PQFIN-TLS-Cipher $ssl_cipher",
        "X-PQFIN-Connection-ID $connection",
        "X-PQFIN-Connection-Requests $connection_requests",
        "X-PQFIN-Session-Reused $ssl_session_reused",
        "X-PQFIN-Early-Data $pqfin_early_data",
        'X-PQFIN-Run-ID ""',
        'X-PQFIN-Packet-ID ""',
        'X-PQFIN-Client-Request-ID ""',
    ):
        assert config.count("proxy_set_header " + required + ";") == 4
    log_format = config.split("log_format pqfin_tls_json", 1)[1].split("access_log", 1)[0]
    assert "Authorization" not in log_format
    assert "INTERNAL_TOKEN" not in log_format
    assert "request_body" not in log_format
    assert "$upstream_http_x_pqfin_run_id" in log_format
    assert "$upstream_http_x_pqfin_packet_id" in log_format
    assert "$upstream_http_x_pqfin_client_request_id" in log_format
    assert config.count("add_header X-PQFIN-Request-ID $request_id always;") == 2
    assert config.count("proxy_hide_header Authorization;") == 4
    assert config.count("proxy_hide_header X-PQFIN-Internal-Token;") == 4
    assert config.count("ssl_ecdh_curve X25519MLKEM768;") == 1
    assert config.count("ssl_ecdh_curve X25519;") == 1
