"""Hidden raw bank API; control-wrapper exceptions never cross this boundary."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from tools.contracts.canonical_encoding import load_json
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

from .service import verification_response, verify_packet

router = APIRouter(prefix="/api/pqc/v1/bank", include_in_schema=False)
_ERRORS = load_json((Path(__file__).resolve().parents[4] / "contracts/v1/errors.json").read_bytes())
MAX_BODY = 16 * 1024 * 1024


def error_response(error: ContractError):
    return JSONResponse(error.as_dict(), status_code=_ERRORS.get(error.code, _ERRORS["INTERNAL_ERROR"])["bank_http_status"])


async def read_packet(request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise ContractError("PACKET_SYNTAX_INVALID", "Bank packet requires application/json")
    if request.query_params:
        raise ContractError("PACKET_SYNTAX_INVALID", "Bank packet query parameters are forbidden")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise ContractError("LIMIT_EXCEEDED", "Bank packet exceeds the 16 MiB body bound")
        raw.extend(chunk)
    packet = load_json(bytes(raw))
    validate("payment_packet", packet)
    return packet


def identity_headers(packet):
    return {"X-PQFIN-Run-ID": packet["run_id"], "X-PQFIN-Packet-ID": packet["packet_id"], "X-PQFIN-Client-Request-ID": packet["request_id"]}


@router.post("/verify-packet", name="pqc.bank.verify_packet")
async def verify_route(request: Request):
    packet = None
    try:
        packet = await read_packet(request)
        verified = await run_in_threadpool(verify_packet, packet, request.state.pqfin_gateway)
        return JSONResponse(verification_response(packet, verified), headers=identity_headers(packet))
    except ContractError as error:
        response = error_response(error)
        if packet is not None:
            response.headers.update(identity_headers(packet))
        from app.utils import radar_log

        radar_log("PQC bank verification refused", level="WARNING", data={"error_code": error.code})
        return response
    except Exception:
        # PrettyErrors displays locals. Do not forward bank exceptions that
        # could hold packet/key buffers into that control-side handler.
        return error_response(ContractError("INTERNAL_ERROR", "Bank verification failed"))
