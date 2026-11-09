"""Bounded trusted receiver route inside the original FastAPI application."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from guard import SecurityConfig, SecurityDecorator
from starlette.types import ASGIApp, Receive, Scope, Send

from app.business.pqc.control_support import control_keys
from app.utils import Fail, Success, radar_log
from benchmark.receiver import confirm_tls_packet
from benchmark.store import Store
from benchmark.types import exact, uuid_text
from profiles.tls.benchmark_gateway import RECEIVER_PATH, TrustedGateway, authenticate_scope, prepare_receiver
from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError

router = APIRouter(tags=["PQC benchmark receiver"])
receiver_security = SecurityDecorator(SecurityConfig(enable_redis=False))


@router.post(RECEIVER_PATH, name="pqc.bench.receiver")
@receiver_security.bypass(checks=["rate_limit", "penetration"])
async def receive_packet(request: Request):
    try:
        trusted = getattr(request.state, "benchmark_gateway", None)
        if type(trusted) is not TrustedGateway:
            raise ContractError("UNAUTHORIZED", "Receiver requires the authenticated gateway boundary")
        chunks = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > 16 * 1024 * 1024:
                raise ContractError("LIMIT_EXCEEDED", "Receiver body exceeds its fixed size bound")
            chunks.append(chunk)
        packet = load_json(b"".join(chunks))
        from benchmark.cycle_protocol import FIELDS, receive

        fixed = isinstance(packet, dict) and packet.get("spec_version") == "bench-4"
        if not fixed and trusted.connection_requests != 1:
            raise ContractError("PROFILE_MISMATCH", "Legacy experiments require one fresh connection per packet")
        exact(packet, FIELDS if fixed else {"group_id", "case_id", "repeat_index", "request_id", "records"}, "packet")
        group_id, case_id = uuid_text(packet["group_id"]), uuid_text(packet["case_id"])
        store = Store()
        case_path = store.group_path(group_id) / "cases" / case_id
        context = store.read_json(case_path / "context.json", 256 * 1024)
        group_config = store.group_config(context["owner_id"], group_id)
        if not any(case["case_id"] == case_id for case in group_config["cases"]):
            raise ContractError("RUN_CONTEXT_MISMATCH", "Receiver case is not registered in this group")
        if store.read_json(store.group_path(group_id) / "status.json")["status"] != "running":
            raise ContractError("INVALID_STATE_TRANSITION", "Receiver group is not running")

        result = await asyncio.to_thread(receive, store, packet, trusted.profile_id) if fixed else await asyncio.to_thread(confirm_tls_packet, packet, context, trusted.profile_id)
        response = Success(data=control_keys(result))
        response.headers.update({"X-Bench-Group-ID": group_id, "X-Bench-Case-ID": case_id, "X-Bench-Repeat-Index": str(packet["repeat_index"]), "X-Bench-Client-Request-ID": packet["request_id"]})
        return response
    except ContractError as error:
        radar_log("Benchmark receiver rejected a packet", level="WARNING", data={"error_code": error.code})
        return Fail(code="4400", msg=str(error), data=control_keys(error.as_dict()))
    except FileNotFoundError:
        return Fail(code="4400", msg="Receiver context is unavailable", data={"errorCode": "RUN_CONTEXT_MISMATCH", "field": None, "message": "Receiver context is unavailable"})


class ReceiverBoundary:
    """Authenticate before framework request logging; strip transport credentials."""

    def __init__(self, application: ASGIApp) -> None:
        self.application = application
        self.credential_paths = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("path") != RECEIVER_PATH:
            await self.application(scope, receive, send)
            return
        try:
            if self.credential_paths is None:
                self.credential_paths = prepare_receiver()
            trusted = authenticate_scope(dict(scope), credential_paths=self.credential_paths)
        except (ContractError, OSError, RuntimeError, ValueError):
            radar_log("Benchmark gateway authentication refused", level="WARNING")
            await Fail(code="4400", msg="Trusted benchmark gateway required", data={"errorCode": "UNAUTHORIZED", "message": "Trusted benchmark gateway required", "field": None})(scope, receive, send)
            return
        sanitized = dict(scope)
        # Only authenticated, bounded experiment traffic receives Guard's
        # route-level rate/payload-heuristic exemption. This protocol verifies
        # exact payload digests and bounds itself; other checks still run.
        sanitized["state"] = dict(scope.get("state", {}), benchmark_gateway=trusted, guard_decorator=receiver_security, guard_route_id=receive_packet._guard_route_id)
        sanitized["headers"] = [
            (key, value) for key, value in scope.get("headers", ()) if key.lower() not in {b"authorization", b"cookie", b"proxy-authorization"} and not key.lower().startswith(b"x-pqfin-")
        ]
        await self.application(sanitized, receive, send)
