"""Real operator permissions, owner boundaries, HTTP aliases and route ordering."""

from __future__ import annotations

from uuid import uuid4

from tests.business.pqc import fixtures


async def verify(checks):
    from app import fastapi_app
    from app.business.pqc.init_data import API_ROUTES, init
    from app.business.pqc.orchestration.control import router as control_router
    from app.business.pqc.orchestration.read_routes import router as read_router
    from app.core.cache import refresh_all_cache, refresh_user_roles
    from app.system.api.utils import refresh_api_list
    from app.system.models import Role
    from app.system.services.init_helper import _route_key_index
    from tests.business.pqc.gates import _http_role_without_api, _http_token, _http_user
    from tools.contracts.boundary import normalize_control

    fastapi_app.include_router(control_router)
    fastapi_app.include_router(read_router)
    mounted = _route_key_index()
    checks.check(all(mounted.get(key) == value for key, value in API_ROUTES.items()), "Missing route keys: " + repr([key for key, value in API_ROUTES.items() if mounted.get(key) != value]))
    async with fixtures.root_app_http_client() as (client, redis):
        await refresh_api_list()
        await init()
        role = await Role.get(role_code="R_PQC_OPERATOR")
        checks.equal(role.data_scope, "self")
        user = await _http_user(role=role)
        other = await _http_user(role=role)
        denied = await _http_user(role=await _http_role_without_api())
        for item in (user, other, denied):
            await refresh_user_roles(redis, item.id)
        await refresh_all_cache(redis)
        headers = {"Authorization": "Bearer " + _http_token(user.id, user.user_name)}
        other_headers = {"Authorization": "Bearer " + _http_token(other.id, other.user_name)}
        prefix = "/api/v1/business/pqc/v1"
        response = await client.post(prefix + "/datasets", json=dict(controlContractVersion="1.1.0", clientRequestId=str(uuid4()), counts=[1]), headers=headers)
        if response.json().get("code") != "0000":
            raise AssertionError(f"Operator creation rejected: HTTP {response.status_code}, code {response.json().get('code')}, message {response.json().get('msg')}")
        data = normalize_control(response.status_code, response.json())
        checks.equal(len(data["datasets"]), 1)
        uid = data["datasets"][0]["dataset_id"]
        response = await client.get(prefix + "/datasets", headers=headers)
        checks.equal(normalize_control(response.status_code, response.json())["total"], 1)
        response = await client.delete(prefix + "/datasets/" + uid, headers=other_headers)
        checks.equal(response.json()["data"]["errorCode"], "NOT_DECLARED")
        response = await client.post(prefix + "/datasets", json=dict(controlContractVersion="1.1.0", clientRequestId=str(uuid4()), counts=[1], seed=42), headers=headers)
        checks.check(response.json()["code"] != "0000")
        response = await client.post(prefix + "/datasets", json=dict(controlContractVersion="1.1.0", control_contract_version="1.1.0", clientRequestId=str(uuid4()), counts=[1]), headers=headers)
        checks.check(response.json()["code"] != "0000", "Reject simultaneous aliases")
        response = await client.get(prefix + "/experiment-options", headers=headers)
        checks.check(normalize_control(response.status_code, response.json())["signatures"])
        response = await client.post(prefix + "/experiments/preview", json=dict(controlContractVersion="1.1.0", datasetIds=[], signatures=[], keyEstablishmentIds=[], scenarios=[]), headers=headers)
        checks.check(not normalize_control(response.status_code, response.json())["can_execute"], "preview path is not shadowed by UUID path")
        response = await client.get(prefix + "/datasets", headers={"Authorization": "Bearer " + _http_token(denied.id, denied.user_name)})
        checks.check(response.json()["code"] != "0000", "Ordinary role without API grants is refused")
