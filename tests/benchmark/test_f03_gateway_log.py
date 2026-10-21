"""The trusted event may commit just after the response reaches curl."""

import json
import unittest
from unittest.mock import Mock, patch

from profiles.tls import benchmark_gateway as gateway
from tools.contracts.errors import ContractError


class GatewayLogTests(unittest.TestCase):
    def test_waits_for_committed_matching_event(self) -> None:
        request_id = "a" * 32
        packet = {"group_id": "g", "case_id": "c", "request_id": "r", "repeat_index": 1}
        row = {
            "nginx_request_id": request_id,
            "profile_id": "p",
            "protocol": "TLSv1.3",
            "cipher": "TLS_AES_128_GCM_SHA256",
            "connection_requests": "1",
            "session_reused": ".",
            "group_id": "g",
            "case_id": "c",
            "client_request_id": "r",
            "repeat_index": "1",
            "group": "X25519",
            "early_data": "",
        }
        store = Mock()
        store.read.side_effect = [b'{"partial":', json.dumps(row).encode() + b'\n{"partial":']
        with patch.object(gateway, "_store", return_value=store), patch.object(gateway.time, "sleep") as sleep:
            actual = gateway.read_access_event(
                request_id,
                packet,
                {"id": "p", "expected_group": "X25519", "configured_authentication_id": "auth-ecdsa-p256", "certificate": {}, "probe": {"probe_certificate_verify_scheme": "ecdsa_secp256r1_sha256"}},
            )
        self.assertEqual(actual["actual_group"], "X25519")
        sleep.assert_called_once_with(0.005)

    def test_missing_event_still_fails_closed(self) -> None:
        store = Mock()
        store.read.return_value = b""
        with patch.object(gateway, "_store", return_value=store), patch.object(gateway.time, "monotonic", side_effect=[0, 2]):
            with self.assertRaises(ContractError):
                gateway.read_access_event("a" * 32, {}, {})
