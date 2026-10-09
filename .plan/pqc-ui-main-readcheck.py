"""Verify the deployed UI's authenticated initial reads without creating workloads."""
from __future__ import annotations

from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import stat

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(json.loads((ROOT / ".plan/environment.lock.json").read_bytes())["runtime_data_root"])
assert Path.cwd() == ROOT and os.getuid() == 1000
actor_path = DATA / "tls-payments/application-p10-main/actor.json"
assert actor_path.resolve() == actor_path and not actor_path.is_symlink()
info = actor_path.lstat()
assert stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600
actor = json.loads(actor_path.read_bytes())
observations = []


def request(method: str, path: str, body: dict | None = None, token: str | None = None) -> object:
    connection = http.client.HTTPConnection("127.0.0.1", 19528, timeout=10)
    try:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        connection.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
        response = connection.getresponse()
        raw = response.read(1024 * 1024 + 1)
        assert len(raw) <= 1024 * 1024
        envelope = json.loads(raw)
        observations.append(dict(method=method, path=path, http_status=response.status, code=envelope.get("code")))
        assert response.status == 200 and envelope.get("code") == "0000"
        return envelope["data"]
    finally:
        connection.close()


token = None
try:
    login = request("POST", "/api/v1/auth/login", {"userName": actor["username"], "password": actor["password"]})
    assert isinstance(login, dict) and isinstance(login.get("token"), str)
    token = login["token"]
    del login
    capabilities = request("GET", "/api/v1/business/pqc/v1/capabilities", token=token)
    assert isinstance(capabilities, dict) and isinstance(capabilities.get("algorithms"), list)
    profiles = capabilities.get("tlsProfiles", capabilities.get("tls_profiles"))
    assert isinstance(profiles, list) and {item["id"] for item in profiles} >= {"tls-classical-v1", "tls-hybrid-v1"}
    runs = request("GET", "/api/v1/business/pqc/v1/runs?limit=1", token=token)
    assert isinstance(runs, list) and len(runs) <= 1
    del runs
    proof = dict(
        status="PASS", verified_at_utc=datetime.now(timezone.utc).isoformat(),
        ui_origin="http://127.0.0.1:19528", api_port=20999,
        authenticated_real_requests=observations,
        observed_tls_profile_ids=sorted(item["id"] for item in profiles),
        business_read_limit=1, business_data_exported=False, credentials_or_tokens_exported=False,
        new_datasets_or_runs_created=False, schema_or_permissions_modified=False,
        scope="Both pages' initial capabilities and bounded history reads through the deployed UI proxy",
    )
    (ROOT / ".plan/changes/PQC-ui-5001-main-readcheck-20261009.json").write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(proof))
finally:
    token = None
    actor.clear()
