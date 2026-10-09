"""Executable, isolated P06 business gates with real assertion accounting."""

from __future__ import annotations

import argparse
import ast
import asyncio
import json
import sys
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from typing import Any, Callable
from uuid import UUID, uuid4

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Import first: fixtures configure a UUID-scoped private WSL directory before
# any application module can import framework settings or the ORM.
fixtures = import_module("tests.business.pqc.fixtures")
from app.business.pqc.business import repository  # noqa: E402
from app.business.pqc.business.interfaces import ControlActor  # noqa: E402
from app.business.pqc.domain import service as dataset_service  # noqa: E402
from app.business.pqc.domain.models import AttemptRecord, PaymentItem, RunEventRecord, RunMetadata  # noqa: E402
from app.core.cache import refresh_user_roles  # noqa: E402
from app.core.data_scope import DataScopeType  # noqa: E402
from app.system.models import Menu, MenuType, Role, StatusType, User  # noqa: E402
from app.system.schemas.login import JWTPayload  # noqa: E402
from app.system.security import create_access_token  # noqa: E402
from tests.business.pqc.test_factory import (  # noqa: E402
    make_attempt,
    make_context,
    make_item_result,
    make_run_config,
    make_verified_instruction,
    new_uuid,
)
from tools.contracts import business_validation  # noqa: E402
from tools.contracts.boundary import normalize_control  # noqa: E402
from tools.contracts.errors import ContractError  # noqa: E402

GATES = {f"P06-G{index:02d}" for index in range(1, 7)}


class Checks:
    def __init__(self, gate_id: str):
        self.gate_id = gate_id
        self.assertions = 0

    def check(self, condition: Any, message: str) -> None:
        if not condition:
            raise AssertionError(message)
        self.assertions += 1

    def equal(self, actual: Any, expected: Any, message: str) -> None:
        self.check(actual == expected, message)

    async def error(self, function: Callable[[], Any], code: str, message: str) -> None:
        try:
            result = function()
            if hasattr(result, "__await__"):
                await result
        except ContractError as error:
            self.equal(error.code, code, message)
            return
        raise AssertionError(message + " was accepted")


def _actor() -> ControlActor:
    return ControlActor("p06-test-" + uuid4().hex[:16], True)


async def _http_super_role() -> Role:
    suffix = uuid4().hex[:16]
    home = await Menu.create(
        menu_name="P06 private test home",
        menu_type=MenuType.menu,
        route_name=f"p06-{suffix}",
        route_path=f"/p06-{suffix}",
    )
    return await Role.create(
        role_name=f"p06-{suffix}",
        role_code="R_SUPER",
        data_scope=DataScopeType.all,
        status_type=StatusType.enable,
        by_role_home=home,
    )


async def _http_role_without_api() -> Role:
    """Create an enabled ordinary role with no API grants for a real Guard check."""
    suffix = uuid4().hex[:8]
    home = await Menu.create(
        menu_name="P06 private test limited home",
        menu_type=MenuType.menu,
        route_name=f"p06-limited-{suffix}",
        route_path=f"/p06-limited-{suffix}",
    )
    return await Role.create(
        role_name=f"p06-limited-{suffix}",
        role_code=f"p06-limited-{suffix}",
        data_scope=DataScopeType.self_,
        status_type=StatusType.enable,
        by_role_home=home,
    )


async def _http_user(*, role: Role | None = None, status: StatusType = StatusType.enable) -> User:
    user = await User.create(
        user_name="p06-" + uuid4().hex[:16],
        password=uuid4().hex,
        status_type=status,
    )
    if role is not None:
        await user.by_user_roles.add(role)
    return user


def _http_token(user_id: int, user_name: str, *, expired: bool = False) -> str:
    now = datetime.now(timezone.utc)
    issued_at = now - timedelta(hours=2) if expired else now
    expires_at = now - timedelta(hours=1) if expired else now + timedelta(minutes=5)
    return create_access_token(
        data=JWTPayload(
            data={"userId": user_id, "userName": user_name, "tokenType": "accessToken", "tokenVersion": 0},
            iat=issued_at,
            exp=expires_at,
        )
    )


async def _open(gate_id: str) -> None:
    await fixtures.open_test_database(gate_id.lower().replace("-", "_"))


async def _new_dataset(actor: ControlActor, count: int, seed: int = 12345) -> dict[str, Any]:
    draft = await dataset_service.generate(actor, count, seed)
    return await dataset_service.freeze_dataset(actor, draft["dataset_id"])


async def _new_run(actor: ControlActor, dataset: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    config = make_run_config(dataset)
    run = await repository.create_run(actor, config)
    context = make_context(dataset, config)
    registered = await repository.register_run_context(actor, context)
    return run, registered


async def _gate_g01(checks: Checks) -> None:
    actor = _actor()
    await checks.error(lambda: dataset_service.generate(actor, 0, 1), "LIMIT_EXCEEDED", "empty Dataset generation is rejected")
    await checks.error(lambda: dataset_service.generate(actor, 1, -1), "LIMIT_EXCEEDED", "negative business seed is rejected")
    for count in (1, 100, 1000):
        first = await _new_dataset(actor, count, 0xC0FFEE)
        second = await _new_dataset(actor, count, 0xC0FFEE)
        checks.equal(len(first["items"]), count, f"frozen Dataset contains {count} payments")
        checks.equal(first["state"], "FROZEN", f"{count}-item Dataset is frozen")
        checks.equal(first["dataset_digest"], second["dataset_digest"], f"seed reproduces exact {count}-item B05 digest")
        checks.equal(first["items"], second["items"], f"seed reproduces all {count} payment fields")
        checks.check(all(item["payer_id"] == "enterprise-test" for item in first["items"]), "all fixtures use the fixed synthetic payer")
        checks.check(sum(item["amount_fen"] for item in first["items"]) <= 10**15, "integer total stays within frozen contract bound")
        await checks.error(
            lambda dataset=first: dataset_service.replace_items(actor, dataset["dataset_id"], dataset["items"]),
            "DATASET_CONFLICT",
            "frozen content rejects replacement",
        )
        if count == 1:
            clone = await dataset_service.clone_dataset(actor, first["dataset_id"])
            checks.check(clone["dataset_id"] != first["dataset_id"] and clone["state"] == "DRAFT", "editing requires an independent DRAFT clone")
            await dataset_service.replace_items(actor, clone["dataset_id"], clone["items"])
            unchanged = await dataset_service.get_dataset(actor, first["dataset_id"])
            checks.equal(unchanged["dataset_digest"], first["dataset_digest"], "editing a clone leaves source digest unchanged")

    corrupted = await _new_dataset(actor, 1, 66)
    row = await PaymentItem.filter(dataset_id=corrupted["dataset_id"]).first()
    checks.check(row is not None, "frozen content corruption target exists")
    if row is None:
        raise AssertionError("frozen content corruption target is missing")
    row.purpose = row.purpose + "-tampered"
    await row.save(update_fields=["purpose"])
    await checks.error(
        lambda: dataset_service.get_dataset_items(actor, corrupted["dataset_id"], 1, 1),
        "DATASET_CONFLICT",
        "frozen Dataset pagination validates full B05 bytes before returning a slice",
    )


async def _gate_g02(checks: Checks) -> None:
    actor = _actor()
    dataset = await _new_dataset(actor, 2, 22)
    run_a, context_a = await _new_run(actor, dataset)
    run_b, context_b = await _new_run(actor, dataset)
    checks.check(run_a["run_id"] != run_b["run_id"], "one frozen Dataset can back two independent Runs")
    first_payment = dataset["items"][0]
    result = await repository.accept_verified(make_verified_instruction(context_a, first_payment))
    checks.equal(result["item"]["state"], "ACCEPTED", "first Run accepts the sealed payment")
    rows_a = await repository.get_run_items(actor, run_a["run_id"], 1, 10)
    rows_b = await repository.get_run_items(actor, run_b["run_id"], 1, 10)
    checks.equal(rows_a["items"][0]["state"], "ACCEPTED", "acceptance belongs to the selected Run")
    checks.equal(rows_b["items"][0]["state"], "PENDING", "the second Run remains independent")
    checks.equal(context_b["dataset_digest"], dataset["dataset_digest"], "both RunContexts reference the identical immutable Dataset")
    reloaded = await dataset_service.get_dataset(actor, dataset["dataset_id"])
    checks.equal(reloaded["dataset_digest"], dataset["dataset_digest"], "Run execution does not mutate shared Dataset content")


async def _gate_g03(checks: Checks) -> None:
    actor = _actor()
    dataset = await _new_dataset(actor, 1, 33)
    run, context = await _new_run(actor, dataset)
    instruction = make_verified_instruction(context, dataset["items"][0])
    results = await asyncio.gather(*(repository.accept_verified(instruction) for _ in range(12)))
    checks.equal(sum(result["item"]["duplicate"] is False for result in results), 1, "exactly one concurrent submission creates the acceptance")
    checks.equal(sum(result["item"]["duplicate"] is True for result in results), 11, "all other concurrent submissions report duplicate")
    checks.check(all(result["item"]["state"] == "ACCEPTED" for result in results), "every identical sealed retry returns the original accepted result")
    item_page = await repository.get_run_items(actor, run["run_id"], 1, 10)
    checks.equal(item_page["total"], 1, "concurrent duplicates do not add workload rows")
    checks.equal(item_page["items"][0]["state"], "ACCEPTED", "one persisted acceptance remains")
    await checks.error(
        lambda: repository.record_attempt(run["run_id"], make_attempt(run["run_id"], [dataset["items"][0]["payment_id"]])),
        "INVALID_STATE_TRANSITION",
        "an HTTP Attempt cannot be inserted already terminal",
    )
    for index, result in enumerate(results):
        sent = await repository.record_attempt(
            run["run_id"],
            make_attempt(run["run_id"], [dataset["items"][0]["payment_id"]], state="SENT"),
        )
        if index == 0:
            checks.equal(sent["state"], "SENT", "HTTP Attempt is durably correlated before a response is known")
            for field, changed_value in (
                ("packet_id", new_uuid()),
                ("payment_ids", ["payment-999999"]),
                ("started_at", "2026-10-02T08:30:02Z"),
            ):
                changed_identity = deepcopy(sent)
                changed_identity.update({
                    "state": "CONFIRMED",
                    "ended_at": "2026-10-02T08:30:03Z",
                    "http_status": 200,
                    field: changed_value,
                })
                await checks.error(
                    lambda value=changed_identity: repository.finish_attempt(run["run_id"], sent["attempt_id"], value),
                    "CONTENT_CONFLICT",
                    f"Attempt completion cannot change immutable {field}",
                )
            still_sent = await AttemptRecord.get(attempt_id=sent["attempt_id"])
            checks.equal(still_sent.state, "SENT", "identity conflict leaves the pre-response Attempt recoverable")
        final = deepcopy(sent)
        final.update({
            "state": "CONFIRMED",
            "duplicate": result["item"]["duplicate"],
            "ended_at": "2026-10-02T08:30:01Z",
            "reason_code": None,
            "http_status": 200,
        })
        finished = await repository.finish_attempt(run["run_id"], sent["attempt_id"], final)
        if index == 0:
            checks.equal(finished["state"], "CONFIRMED", "Attempt lifecycle finalizes the persisted SENT row")
            repeated = await repository.finish_attempt(run["run_id"], sent["attempt_id"], final)
            checks.equal(repeated, finished, "same terminal Attempt observation is idempotent")
            changed_final = deepcopy(final)
            changed_final["http_status"] = 201
            await checks.error(
                lambda: repository.finish_attempt(run["run_id"], sent["attempt_id"], changed_final),
                "CONTENT_CONFLICT",
                "a different terminal response cannot replace the first Attempt result",
            )
    attempt_count = await AttemptRecord.filter(run_id=run["run_id"]).count()
    duplicate_count = await AttemptRecord.filter(run_id=run["run_id"], duplicate=True).count()
    checks.equal(attempt_count, 12, "every concurrent HTTP attempt has a separate audit row")
    checks.equal(duplicate_count, 11, "duplicate_attempts represents confirmed HTTP responses containing duplicates")


async def _gate_g04(checks: Checks) -> None:
    actor = _actor()
    dataset = await _new_dataset(actor, 1, 44)
    run, context = await _new_run(actor, dataset)
    payment = dataset["items"][0]
    changed = deepcopy(payment)
    changed["purpose"] = changed["purpose"] + "-different"
    conflicting = make_verified_instruction(context, changed)
    await checks.error(
        lambda: repository.accept_verified(conflicting),
        "CONTENT_CONFLICT",
        "verified content outside the frozen workload conflicts",
    )
    pending = await repository.get_run_items(actor, run["run_id"], 1, 10)
    checks.equal(pending["items"][0]["state"], "PENDING", "conflicting verified content cannot decide the item")

    accepted = await repository.accept_verified(make_verified_instruction(context, payment))
    checks.equal(accepted["item"]["state"], "ACCEPTED", "baseline sealed instruction is accepted")

    await checks.error(lambda: repository.accept_verified(conflicting), "CONTENT_CONFLICT", "different content for the accepted payment_id conflicts")
    persisted = await repository.get_run_items(actor, run["run_id"], 1, 10)
    checks.equal(persisted["items"][0]["payload_digest"], accepted["item"]["payload_digest"], "conflicting content cannot overwrite accepted digest")

    stranger = ControlActor("unrelated-test-actor", True)
    await checks.error(
        lambda: repository.get_run(stranger, run["run_id"]),
        "RUN_NOT_FOUND",
        "foreign actors cannot query this Run",
    )
    bad_context = make_context(dataset, run["config"], payer_id="forged-payer")
    await checks.error(
        lambda: repository.register_run_context(actor, bad_context),
        "RUN_CONTEXT_MISMATCH",
        "RunContext cannot bind an unrelated payer identity",
    )
    overflow = deepcopy(payment)
    overflow["amount_fen"] = 10**12 + 1
    await checks.error(
        lambda: make_verified_instruction(context, overflow),
        "INVALID_AMOUNT",
        "overflowing integer fen cannot enter the sealed test factory",
    )


async def _gate_g05(checks: Checks) -> None:
    actor = _actor()
    dataset = await _new_dataset(actor, 1, 55)
    run = await repository.create_run(actor, make_run_config(dataset))
    config = run["config"]
    context = make_context(dataset, config)
    await checks.error(
        lambda: repository.register_run_context(ControlActor(actor.user_id, False), context),
        "UNAUTHORIZED",
        "unauthenticated actors cannot register RunContext",
    )
    await checks.error(lambda: repository.accept_verified({}), "UNAUTHORIZED", "plain dictionary cannot cross the sealed acceptance boundary")

    class Lookalike:
        def as_dict(self):
            return {}

    await checks.error(lambda: repository.accept_verified(Lookalike()), "UNAUTHORIZED", "ordinary classes cannot cross the sealed acceptance boundary")
    source = (ROOT / "app/business/pqc/business/repository.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
            imports.extend(alias.name for alias in node.names)
    checks.check(not any("test_factory" in item or item.endswith("tests.business.pqc") for item in imports), "production repository imports no test factory")
    checks.check("_mint_from_verified_payload" not in source, "production repository cannot mint a sealed instruction")
    checks.check("type(instruction) is not VerifiedInstruction" in source, "production acceptance uses exact sealed-class identity")

    async with fixtures.root_app_http_client() as (client, redis):
        role = await _http_super_role()
        no_api_role = await _http_role_without_api()
        owner_user = await _http_user(role=role)
        stranger_user = await _http_user(role=role)
        no_api_user = await _http_user(role=no_api_role)
        disabled_user = await _http_user(status=StatusType.disable)
        for user in (owner_user, stranger_user, no_api_user):
            await refresh_user_roles(redis, user.id)
        cache_keys = [
            f"user:{owner_user.id}:roles",
            f"user:{owner_user.id}:role_home",
            f"user:{stranger_user.id}:roles",
            f"user:{stranger_user.id}:role_home",
            f"user:{no_api_user.id}:roles",
            f"user:{no_api_user.id}:role_home",
            f"token_version:{owner_user.id}",
            f"token_version:{stranger_user.id}",
            f"token_version:{no_api_user.id}",
        ]
        try:
            endpoint = "/api/v1/business/pqc/v1/datasets/generate"
            missing_token = await client.post(endpoint, json={"n": 2, "seed": 31415})
            checks.equal(missing_token.status_code, 200, "real root app returns its auth envelope for a missing bearer token")
            checks.equal(missing_token.json()["code"], "2100", "missing bearer token is rejected by framework DependAuth")

            expired_token = _http_token(owner_user.id, owner_user.user_name, expired=True)
            expired = await client.post(endpoint, headers={"Authorization": f"Bearer {expired_token}"}, json={"n": 2, "seed": 31415})
            checks.equal(expired.status_code, 200, "expired JWT receives the framework auth response")
            checks.equal(expired.json()["code"], "2103", "expired signed JWT is rejected before control execution")

            disabled_token = _http_token(disabled_user.id, disabled_user.user_name)
            disabled = await client.post(endpoint, headers={"Authorization": f"Bearer {disabled_token}"}, json={"n": 2, "seed": 31415})
            checks.equal(disabled.json()["code"], "2102", "disabled database user cannot authenticate")

            unknown_token = _http_token(9_999_999, "unknown-p06-user")
            unknown = await client.post(endpoint, headers={"Authorization": f"Bearer {unknown_token}"}, json={"n": 2, "seed": 31415})
            checks.equal(unknown.json()["code"], "2101", "valid JWT for an unknown ORM user cannot authenticate")

            no_api_token = _http_token(no_api_user.id, no_api_user.user_name)
            no_api = await client.get(
                "/api/v1/business/pqc/v1/runs?limit=1",
                headers={"Authorization": f"Bearer {no_api_token}"},
            )
            checks.equal(no_api.status_code, 200, "authenticated role without an API grant reaches the real permission Guard")
            checks.equal(no_api.json()["code"], "2201", "real Guard denies a non-superuser role with no Run-list API grant")

            owner_token = _http_token(owner_user.id, owner_user.user_name)
            headers = {"Authorization": f"Bearer {owner_token}"}
            created = await client.post(endpoint, headers=headers, json={"n": 2, "seed": 31415})
            checks.equal(created.status_code, 200, "authorized owner can create a Dataset through the production route")
            checks.equal(created.json()["code"], "0000", "owner Dataset creation returns the canonical success wrapper")
            created_raw = created.json()["data"]
            created_dto = normalize_control(created.status_code, created.json())
            checks.equal(created_dto["dataset_id"], created_raw["datasetId"], "P02 adapter unwraps the actual production control response")
            checks.check("datasetId" in created_raw and "dataset_id" not in created_raw, "production wrapper recursively camel-cases Dataset keys")
            dataset_id = created_dto["dataset_id"]

            frozen = await client.post(f"/api/v1/business/pqc/v1/datasets/{dataset_id}/freeze", headers=headers)
            frozen_dto = normalize_control(frozen.status_code, frozen.json())
            checks.check(len(frozen_dto["dataset_digest"]) == 64, "authenticated freeze route returns the exact B05 digest")
            fetched = await client.get(f"/api/v1/business/pqc/v1/datasets/{dataset_id}", headers=headers)
            fetched_raw = fetched.json()["data"]
            fetched_dto = normalize_control(fetched.status_code, fetched.json())
            checks.equal(fetched_dto["state"], "FROZEN", "owner read returns the frozen Dataset")
            checks.check("paymentId" in fetched_raw["items"][0] and "payment_id" not in fetched_raw["items"][0], "nested payment fields are recursively camel-cased by the real route")
            checks.equal(fetched_dto["items"][0]["payment_id"], "payment-000001", "P02 adapter restores nested canonical payment keys")

            stranger_token = _http_token(stranger_user.id, stranger_user.user_name)
            stranger = await client.get(
                f"/api/v1/business/pqc/v1/datasets/{dataset_id}",
                headers={"Authorization": f"Bearer {stranger_token}"},
            )
            checks.equal(stranger.status_code, 200, "foreign owner receives a handled control error")
            checks.equal(stranger.json()["code"], "4400", "foreign owner cannot read another actor's Dataset")
            checks.equal(stranger.json()["data"]["errorCode"], "NOT_DECLARED", "owner isolation returns the fixed P06 resource category")
        finally:
            await redis.delete(*cache_keys)

    base_tables, latest_tables = await fixtures.migration_rollback_smoke("migration_smoke")
    business_tables = {
        "biz_pqc_dataset",
        "biz_pqc_payment_item",
        "biz_pqc_run",
        "biz_pqc_run_context",
        "biz_pqc_acceptance",
        "biz_pqc_attempt",
        "biz_pqc_run_event",
    }
    checks.check("users" in base_tables, "rolling back P06 preserves the framework's users table")
    checks.check(not (business_tables & base_tables), "rollback to 0001 removes only the seven P06 business tables")
    checks.check(business_tables <= latest_tables, "reapplying 0002 recreates all seven P06 business tables")
    checks.check("users" in latest_tables, "framework tables remain after applying the P06 migration")


def _run_result_example(run: dict[str, Any], item_values: list[dict[str, Any]], counts: dict[str, int], attempts: list[dict[str, Any]]) -> dict[str, Any]:
    value = fixtures.load_example("run_result")
    value["run_id"] = run["run_id"]
    value["state"] = run["state"]
    value["config"] = deepcopy(run["config"])
    value["items"] = deepcopy(item_values)
    value["counts"] = {
        "total": counts["total"],
        "accepted": counts["accepted"],
        "rejected": counts["rejected"],
        "not_sent": counts["not_sent"],
        "unknown": counts["unknown"],
        "pending": counts["pending"],
        "duplicate_attempts": counts["duplicate_attempts"],
    }
    value["attempts"] = deepcopy(attempts)
    value["acceptance_curve"] = []
    if run["state"] in {"COMPLETED", "COMPLETED_WITH_REJECTIONS", "FAILED", "CANCELLED", "RECOVERY_REQUIRED"} and counts["accepted"]:
        value["acceptance_curve"] = [{"elapsed_ms": 0, "unique_accepted": counts["accepted"]}]
    return value


async def _gate_g06(checks: Checks) -> None:
    actor = _actor()
    dataset = await _new_dataset(actor, 6, 66)
    run, context = await _new_run(actor, dataset)
    payments = dataset["items"]
    await repository.accept_verified(make_verified_instruction(context, payments[0]))
    await repository.record_outcome(run["run_id"], make_item_result(payments[1]["payment_id"], "REJECTED", valid=False, reason_code="SIGNATURE_INVALID"))
    await repository.record_outcome(run["run_id"], make_item_result(payments[2]["payment_id"], "UNKNOWN", reason_code="TLS_TRANSPORT_ERROR"))
    await repository.record_outcome(run["run_id"], make_item_result(payments[3]["payment_id"], "NOT_SENT", reason_code="NATIVE_TIMEOUT"))

    first_page = await repository.get_run_items(actor, run["run_id"], 1, 2)
    third_page = await repository.get_run_items(actor, run["run_id"], 3, 2)
    checks.equal(first_page["total"], 6, "item pagination reports database total")
    checks.equal(len(first_page["items"]), 2, "first page respects page size")
    checks.equal(len(third_page["items"]), 2, "later page respects stable order")

    duplicate_sent = await repository.record_attempt(run["run_id"], make_attempt(run["run_id"], [payments[0]["payment_id"]], state="SENT"))
    checks.equal(duplicate_sent["state"], "SENT", "duplicate response correlation is persisted before response processing")
    duplicate_final = deepcopy(duplicate_sent)
    duplicate_final.update({"state": "CONFIRMED", "duplicate": True, "ended_at": "2026-10-02T08:30:01Z", "http_status": 200})
    duplicate = await repository.finish_attempt(run["run_id"], duplicate_sent["attempt_id"], duplicate_final)
    checks.check(duplicate["duplicate"] is True and duplicate["state"] == "CONFIRMED", "only a confirmed HTTP Attempt is marked duplicate")
    repeated_duplicate = await repository.finish_attempt(run["run_id"], duplicate_sent["attempt_id"], duplicate_final)
    checks.equal(repeated_duplicate, duplicate, "same duplicate response completes idempotently")

    unknown_sent = await repository.record_attempt(run["run_id"], make_attempt(run["run_id"], [payments[2]["payment_id"]], state="SENT"))
    unknown_final = deepcopy(unknown_sent)
    unknown_final.update({"state": "UNKNOWN", "ended_at": "2026-10-02T08:30:02Z", "reason_code": "TLS_TRANSPORT_ERROR"})
    unknown_attempt = await repository.finish_attempt(run["run_id"], unknown_sent["attempt_id"], unknown_final)
    checks.check(unknown_attempt["state"] == "UNKNOWN" and unknown_attempt["duplicate"] is False, "uncertain transport remains UNKNOWN and never counts as duplicate")
    await checks.error(lambda: repository.set_run_state(run["run_id"], "RUNNING"), "INVALID_STATE_TRANSITION", "invalid direct state transition is rejected")
    for state in ("PREFLIGHT", "PREPARING", "RUNNING"):
        await repository.set_run_state(run["run_id"], state)
    await repository.append_event(
        run["run_id"],
        {
            "schema_version": "1.0.0",
            "event_type": "PACKET_SENT",
            "state": None,
            "elapsed_ms": None,
            "occurred_at": "2026-10-02T08:40:00Z",
            "payment_id": None,
            "packet_id": new_uuid(),
            "item_result": None,
            "reason_code": None,
        },
    )
    events_a = await repository.get_run_events(actor, run["run_id"], 1, 2)
    events_b = await repository.get_run_events(actor, run["run_id"], 2, 2)
    checks.equal(events_a["total"], 4, "events include three state changes and one packet observation")
    observed_sequences = [event["seq"] for event in events_a["events"] + events_b["events"]]
    checks.equal(observed_sequences, list(range(1, 5)), f"event sequence is monotonic and contiguous across pages: {observed_sequences}")

    await repository.record_outcome(run["run_id"], make_item_result(payments[4]["payment_id"], "NOT_SENT", reason_code="NATIVE_UNAVAILABLE"))
    await repository.record_outcome(run["run_id"], make_item_result(payments[5]["payment_id"], "NOT_SENT", reason_code="NATIVE_UNAVAILABLE"))
    await repository.set_run_state(run["run_id"], "FINALIZING")
    await repository.set_run_state(run["run_id"], "COMPLETED_WITH_REJECTIONS")
    final_run = await repository.get_run(actor, run["run_id"])
    page = await repository.get_run_items(actor, run["run_id"], 1, 100)
    counts = final_run["counts"]
    checks.equal(counts["duplicate_attempts"], 1, "Run duplicate_attempts counts confirmed duplicate HTTP Attempts from storage")
    checks.equal(counts["accepted"] + counts["rejected"] + counts["not_sent"] + counts["unknown"] + counts["pending"], counts["total"], "database item partitions conserve the full workload")
    checks.equal(counts["pending"], 0, "terminal result leaves no pending items")
    checks.equal(counts["unknown"], 1, "transport uncertainty remains UNKNOWN")
    checks.equal(counts["not_sent"], 3, "unsubmitted work remains NOT_SENT")
    checks.equal(counts["rejected"], 1, "confirmed invalid verification remains REJECTED")
    run_result = _run_result_example(final_run, page["items"], counts, [duplicate, unknown_attempt])
    business_validation.validate_run_result(run_result)
    checks.check(True, "terminal RunResult validates actual persisted state/counts and confirmed duplicate Attempt")

    await checks.error(
        lambda: repository.record_outcome(run["run_id"], make_item_result(payments[0]["payment_id"], "REJECTED", valid=False, reason_code="SIGNATURE_INVALID")),
        "CONTENT_CONFLICT",
        "later rejected outcome cannot overwrite an accepted item",
    )

    pending_run, _ = await _new_run(actor, dataset)
    for state in ("PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"):
        await repository.set_run_state(pending_run["run_id"], state)
    pending_event_count = await RunEventRecord.filter(run_id=pending_run["run_id"]).count()
    await checks.error(
        lambda: repository.set_run_state(pending_run["run_id"], "COMPLETED"),
        "RESULT_INCOMPLETE",
        "an all-PENDING Run cannot transition from FINALIZING to COMPLETED",
    )
    pending_after = await repository.get_run(actor, pending_run["run_id"])
    checks.equal(pending_after["state"], "FINALIZING", "failed terminal validation preserves Run state")
    checks.equal(await RunEventRecord.filter(run_id=pending_run["run_id"]).count(), pending_event_count, "failed terminal validation appends no state event")

    non_rejection_dataset = await _new_dataset(actor, 1, 67)
    non_rejection_run, _ = await _new_run(actor, non_rejection_dataset)
    await repository.record_outcome(
        non_rejection_run["run_id"],
        make_item_result(non_rejection_dataset["items"][0]["payment_id"], "NOT_SENT", reason_code="NATIVE_UNAVAILABLE"),
    )
    for state in ("PREFLIGHT", "PREPARING", "RUNNING", "FINALIZING"):
        await repository.set_run_state(non_rejection_run["run_id"], state)
    non_rejection_event_count = await RunEventRecord.filter(run_id=non_rejection_run["run_id"]).count()
    await checks.error(
        lambda: repository.set_run_state(non_rejection_run["run_id"], "COMPLETED_WITH_REJECTIONS"),
        "RESULT_INCOMPLETE",
        "COMPLETED_WITH_REJECTIONS requires at least one REJECTED item",
    )
    non_rejection_after = await repository.get_run(actor, non_rejection_run["run_id"])
    checks.equal(non_rejection_after["state"], "FINALIZING", "rejection-count failure preserves Run state")
    checks.equal(await RunEventRecord.filter(run_id=non_rejection_run["run_id"]).count(), non_rejection_event_count, "rejection-count failure appends no state event")

    async with fixtures.root_app_http_client() as (client, redis):
        role = await _http_super_role()
        owner_user = await _http_user(role=role)
        stranger_user = await _http_user(role=role)
        for user in (owner_user, stranger_user):
            await refresh_user_roles(redis, user.id)
        cache_keys = [
            f"user:{owner_user.id}:roles",
            f"user:{owner_user.id}:role_home",
            f"user:{stranger_user.id}:roles",
            f"user:{stranger_user.id}:role_home",
        ]
        try:
            http_actor = ControlActor(str(owner_user.id), True)
            http_dataset = await _new_dataset(http_actor, 3, 68)
            http_run, _ = await _new_run(http_actor, http_dataset)
            await repository.set_run_state(http_run["run_id"], "PREFLIGHT")
            newer_http_run, _ = await _new_run(http_actor, http_dataset)
            old_record = await RunMetadata.get(run_id=UUID(http_run["run_id"]))
            new_record = await RunMetadata.get(run_id=UUID(newer_http_run["run_id"]))
            old_record.created_at = datetime(2026, 1, 1, 0, 0, 0)
            new_record.created_at = datetime(2026, 1, 2, 0, 0, 0)
            await old_record.save(update_fields=["created_at"])
            await new_record.save(update_fields=["created_at"])
            owner_token = _http_token(owner_user.id, owner_user.user_name)

            run_list_response = await client.get(
                "/api/v1/business/pqc/v1/runs?limit=20",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            run_list_raw = run_list_response.json()["data"]
            run_list = normalize_control(run_list_response.status_code, run_list_response.json())
            checks.equal(
                [entry["run_id"] for entry in run_list],
                [newer_http_run["run_id"], http_run["run_id"]],
                "real Run list is owner-scoped and ordered by created_at descending",
            )
            checks.equal(run_list[1]["counts"]["total"], 3, "Run list summaries carry authoritative workload counts")
            checks.check("runId" in run_list_raw[0] and "run_id" not in run_list_raw[0], "Run list uses the real recursive camel-case wrapper")

            summary_response = await client.get(
                f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            summary_raw = summary_response.json()["data"]
            summary_dto = normalize_control(summary_response.status_code, summary_response.json())
            checks.equal(summary_dto["run_id"], http_run["run_id"], "Run summary is bound to the requested Run")
            checks.equal(summary_dto["state"], "PREFLIGHT", "Run summary returns current persisted state")
            checks.equal(summary_dto["counts"]["pending"], 3, "Run summary includes the pending partition")
            checks.check("datasetDigest" in summary_raw and "dataset_digest" not in summary_raw, "Run summary fields are wrapped using the framework casing")

            empty_result_response = await client.get(
                f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}/result",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            checks.check(
                normalize_control(empty_result_response.status_code, empty_result_response.json()) is None,
                "Run result remains null until a worker has persisted a result",
            )

            saved_summary = await repository.get_run(http_actor, http_run["run_id"])
            saved_page = await repository.get_run_items(http_actor, http_run["run_id"], 1, 100)
            result_snapshot = _run_result_example(saved_summary, saved_page["items"], saved_summary["counts"], [])
            business_validation.validate_run_result(result_snapshot)
            old_record.result_snapshot = deepcopy(result_snapshot)
            await old_record.save(update_fields=["result_snapshot"])
            result_response = await client.get(
                f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}/result",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            result_dto = normalize_control(result_response.status_code, result_response.json())
            checks.equal(result_dto, result_snapshot, "Run result route returns the complete validated P02 snapshot")
            isolated_result = await repository.get_run_result(http_actor, http_run["run_id"])
            isolated_result["counts"]["pending"] = 999
            reread_result = await repository.get_run_result(http_actor, http_run["run_id"])
            checks.equal(reread_result["counts"]["pending"], 3, "Run result reads return a deep copy of persisted JSON")
            await checks.error(
                lambda: repository.list_runs(http_actor, 21),
                "LIMIT_EXCEEDED",
                "Run list enforces the public 20-item maximum",
            )
            items_response = await client.get(
                f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}/items?page=1&page_size=1",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            items_raw = items_response.json()["data"]
            items_dto = normalize_control(items_response.status_code, items_response.json())
            checks.equal(items_dto["total"], 3, "real root run-items route returns the persisted workload total")
            checks.equal(len(items_dto["items"]), 1, "real root run-items route applies page_size")
            checks.check("paymentId" in items_raw["items"][0] and "payment_id" not in items_raw["items"][0], "run-item wrapper recursively camel-cases item fields")
            checks.equal(items_dto["items"][0]["payment_id"], "payment-000001", "P02 normalizer restores canonical run-item keys")

            events_response = await client.get(
                f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}/events?after_seq=0&limit=1",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            events_raw = events_response.json()["data"]
            events_dto = normalize_control(events_response.status_code, events_response.json())
            checks.equal(len(events_dto), 1, "real root run-events route returns the requested cursor page")
            checks.equal(events_dto[0]["event_type"], "STATE_CHANGED", "run-events route preserves the contract event type")
            checks.check("eventType" in events_raw[0] and "event_type" not in events_raw[0], "event wrapper recursively camel-cases event fields")
            later_events = await client.get(
                f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}/events?after_seq=1&limit=1",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            checks.equal(normalize_control(later_events.status_code, later_events.json()), [], "after_seq cursor excludes previously observed events")

            stranger_token = _http_token(stranger_user.id, stranger_user.user_name)
            stranger_response = await client.get(
                f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}/items?page=1&page_size=1",
                headers={"Authorization": f"Bearer {stranger_token}"},
            )
            checks.equal(stranger_response.json()["code"], "4400", "foreign actor cannot read another owner's Run items")
            checks.equal(stranger_response.json()["data"]["errorCode"], "RUN_NOT_FOUND", "Run owner isolation hides the resource with the fixed category")

            stranger_run_list = await client.get(
                "/api/v1/business/pqc/v1/runs?limit=20",
                headers={"Authorization": f"Bearer {stranger_token}"},
            )
            checks.equal(normalize_control(stranger_run_list.status_code, stranger_run_list.json()), [], "foreign owner Run list reveals no other actor's Runs")
            for suffix in ("", "/result"):
                hidden_run = await client.get(
                    f"/api/v1/business/pqc/v1/runs/{http_run['run_id']}{suffix}",
                    headers={"Authorization": f"Bearer {stranger_token}"},
                )
                checks.equal(hidden_run.json()["code"], "4400", f"foreign owner cannot read Run endpoint {suffix or 'summary'}")
                checks.equal(hidden_run.json()["data"]["errorCode"], "RUN_NOT_FOUND", f"foreign owner Run endpoint {suffix or 'summary'} hides the resource")
            await checks.error(
                lambda: repository.get_run_result(ControlActor(str(stranger_user.id), True), http_run["run_id"]),
                "RUN_NOT_FOUND",
                "repository denies a foreign owner access to the persisted result",
            )

            old_record.result_snapshot = {"schema_version": "1.0.0"}
            await old_record.save(update_fields=["result_snapshot"])
            await checks.error(
                lambda: repository.get_run_result(http_actor, http_run["run_id"]),
                "SCHEMA_INVALID",
                "stored RunResult is rejected unless the entire P02 DTO validates",
            )
        finally:
            await redis.delete(*cache_keys)


_GATE_RUNNERS = {
    "P06-G01": _gate_g01,
    "P06-G02": _gate_g02,
    "P06-G03": _gate_g03,
    "P06-G04": _gate_g04,
    "P06-G05": _gate_g05,
    "P06-G06": _gate_g06,
}


async def _run(gate_id: str) -> dict[str, Any]:
    checks = Checks(gate_id)
    await _open(gate_id)
    try:
        await _GATE_RUNNERS[gate_id](checks)
        if checks.assertions <= 0:
            raise AssertionError("a P06 gate cannot pass without real assertions")
        return {"gate_id": gate_id, "status": "PASS", "assertions": checks.assertions, "skipped": 0}
    except Exception as error:
        return {"gate_id": gate_id, "status": "FAIL", "assertions": checks.assertions, "skipped": 0, "error": f"{type(error).__name__}: {error}"}
    finally:
        await fixtures.close_test_database()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", choices=sorted(GATES), required=True)
    args = parser.parse_args()
    try:
        result = asyncio.run(_run(args.gate))
    except Exception as error:
        result = {"gate_id": args.gate, "status": "FAIL", "assertions": 0, "skipped": 0, "error": f"{type(error).__name__}: {error}"}
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
