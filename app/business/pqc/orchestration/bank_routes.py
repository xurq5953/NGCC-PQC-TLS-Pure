"""S03: real TLS verification followed by durable simulated acceptance."""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.business.pqc.bank_transport.router import error_response, identity_headers, read_packet
from app.business.pqc.bank_transport.service import verify_packet
from app.business.pqc.bank_transport.storage import BANK_ROOT, write_once
from app.business.pqc.business import repository as business
from app.utils import radar_log
from tools.contracts.canonical_encoding import MAX_PAYLOAD, decode_base64
from tools.contracts.errors import ContractError
from tools.contracts.validate import validate

from .repository import bank_context
from .runtime_files import json_bytes

router = APIRouter(prefix="/api/pqc/v1/bank", include_in_schema=False)


@router.post("/packets", name="pqc.bank.packets")
async def packets(request: Request):
    packet = None
    try:
        packet = await read_packet(request)
        context = await bank_context(packet["run_id"])
        verified = await run_in_threadpool(verify_packet, packet, request.state.pqfin_gateway, context)
        valid = {item.payment["payment_id"]: item for item in verified.instructions}
        rejected = {item["payment_id"]: item["reason_code"] for item in verified.rejections}
        items = []
        for wire in packet["records"]:
            if wire["payment_id"] in valid:
                items.append((await business.accept_verified(valid[wire["payment_id"]]))["item"])
            else:
                item = dict(
                    payment_id=wire["payment_id"],
                    state="REJECTED",
                    valid=False,
                    duplicate=False,
                    reason_code=rejected[wire["payment_id"]],
                    payload_digest=hashlib.sha256(decode_base64(wire["payload_b64"], MAX_PAYLOAD)).hexdigest(),
                )
                items.append(await business.record_outcome(packet["run_id"], item))
        result = dict(
            schema_version="1.0.0",
            run_id=packet["run_id"],
            packet_id=packet["packet_id"],
            request_id=packet["request_id"],
            items=items,
            accepted_count=sum(i["state"] == "ACCEPTED" for i in items),
            rejected_count=sum(i["state"] == "REJECTED" for i in items),
            duplicate_count=sum(i["duplicate"] for i in items),
        )
        validate("packet_result", result)
        write_once(BANK_ROOT / "evidence" / ("bank-accept-" + verified.gateway_context["nginx_request_id"] + ".json"), json_bytes(dict(result=result, gateway_context=dict(verified.gateway_context))))
        return JSONResponse(result, headers=identity_headers(packet))
    except ContractError as error:
        response = error_response(error)
        if packet is not None:
            response.headers.update(identity_headers(packet))
        radar_log("PQC bank acceptance refused", level="WARNING", data={"error_code": error.code})
        return response
    except Exception:
        return error_response(ContractError("INTERNAL_ERROR", "Bank acceptance failed"))
