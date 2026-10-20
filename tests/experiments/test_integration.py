"""Isolated real migration/transaction/ownership assertions; no deployed data reads."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from tests.business.pqc import fixtures
from tests.experiments.checks import Checks


async def main():
    from app.business.pqc.business.interfaces import ControlActor
    from app.business.pqc.domain import management
    from app.business.pqc.domain import service as datasets
    from app.business.pqc.domain.models import Acceptance, Dataset, ExperimentCase, RunMetadata
    from app.business.pqc.experiments import catalog, service

    c = Checks()
    from tests.experiments.upgrade import verify

    await verify(c)
    await fixtures.open_test_database("experiment_integration")
    try:
        actor = ControlActor("experiment-owner", True)
        request = dict(control_contract_version="1.1.0", client_request_id=str(uuid4()), counts=[1, 100, 1000])
        result = await management.create_managed_datasets(actor, request)
        c.equal([item["item_count"] for item in result["datasets"]], [1, 100, 1000])
        c.check(all(item["state"] == "FROZEN" for item in result["datasets"]))
        c.equal((await management.create_managed_datasets(actor, request))["datasets"], result["datasets"])
        await c.rejects_async(lambda: management.create_managed_datasets(actor, dict(request, counts=[1])), "IDEMPOTENCY_CONFLICT")
        for seed in (0, 4294967295):
            value = await management.create_managed_datasets(actor, dict(request, client_request_id=str(uuid4()), counts=[1]), random_bits=lambda bits: seed)
            c.equal(value["datasets"][0]["seed"], seed)
        c.equal(await RunMetadata.all().count(), 0)
        options = catalog.options()
        sigs = [item["selection"] for item in options["signatures"] if item["capability"]["available"]][:2]
        keys = [item["key_establishment_id"] for item in options["key_establishments"] if item["available"]]
        c.check(len(sigs) == 2 and len(keys) == 2, "Requires two real available signatures and TLS bindings")
        selection = dict(control_contract_version="1.1.0", dataset_ids=[item["dataset_id"] for item in result["datasets"][:2]], signatures=sigs, key_establishment_ids=keys, scenarios=["normal"])
        preview = await service.preview(actor, selection)
        c.check(preview["can_execute"], str(preview["invalid_selections"]))
        c.equal(preview["case_count"], 8)
        body = dict(selection, client_request_id=str(uuid4()), preview_hash=preview["preview_hash"])
        group = await service.create(actor, body)
        c.equal(group["case_count"], 8)
        c.equal((await service.create(actor, body))["experiment_id"], group["experiment_id"])
        c.equal(await RunMetadata.all().count(), 0)
        c.equal(await ExperimentCase.all().count(), 8)
        await c.rejects_async(lambda: management.delete_dataset(actor, selection["dataset_ids"][0]), "DATASET_IN_USE")
        await c.rejects_async(lambda: service.summary(ControlActor("other-owner", True), group["experiment_id"]), "EXPERIMENT_NOT_FOUND")
        await c.rejects_async(lambda: management.delete_dataset(ControlActor("other-owner", True), selection["dataset_ids"][0]), "NOT_DECLARED")
        cancelled = await service.cancel(actor, group["experiment_id"])
        c.equal(cancelled["status"], "CANCELLED")
        c.equal(cancelled["cancelled_count"], 8)
        await management.delete_dataset(actor, selection["dataset_ids"][0])
        await management.delete_dataset(actor, selection["dataset_ids"][0])
        c.check((await datasets.get_dataset(actor, selection["dataset_ids"][0]))["items"])
        c.equal((await service.list_cases(actor, group["experiment_id"], 1, 20, results=True))["total"], 8)
        draft = await datasets.generate(actor, 1, 42)
        draft_selection = dict(selection, dataset_ids=[draft["dataset_id"]])
        draft_preview = await service.preview(actor, draft_selection)
        c.check(draft_preview["can_execute"])
        c.equal((await Dataset.get(dataset_id=draft["dataset_id"])).state, "DRAFT")
        second = await service.create(actor, dict(draft_selection, client_request_id=str(uuid4()), preview_hash=draft_preview["preview_hash"]))
        c.equal((await Dataset.get(dataset_id=draft["dataset_id"])).state, "FROZEN")
        from app.business.pqc.experiments import scheduler
        from app.business.pqc.experiments.inputs import ensure_case_inputs, ensure_json
        from app.business.pqc.orchestration import repository as run_repository
        from app.business.pqc.orchestration import runtime_files as files
        from worker.pqc.lease import SingleWorkerLease

        root = fixtures.TEST_ROOT / "inputs"
        root.mkdir(mode=0o700)
        files.RUNTIME, files.RUNS = root, root / "runs"
        with SingleWorkerLease() as lease:
            pending = await ExperimentCase.filter(group_id=second["experiment_id"]).order_by("ordinal").first()
            reserved = pending.planned_run_id
            await scheduler.materialize(lease, pending.case_id)
            case = await ExperimentCase.get(case_id=pending.case_id)
            c.equal(case.phase, "MATERIALIZED")
            c.equal(case.run_id, reserved)
            c.equal(await run_repository.claim_next(lease), None, "MATERIALIZED cannot be claimed")
            root_run = files.run_directory(str(reserved), create=True)
            ensure_json(root_run / "config.json", case.run_config_snapshot)
            await scheduler.repair_inputs(case)
            case = await ExperimentCase.get(case_id=case.case_id)
            c.equal(case.phase, "READY")
            ensure_case_inputs(case)
            c.equal((await ExperimentCase.get(case_id=case.case_id)).planned_run_id, reserved)
            # Both files survive a crash before the READY transaction. Replaying
            # materialization/input repair must retain all identities and bytes.
            saved_config = (root_run / "config.json").read_bytes()
            saved_metadata = (root_run / "experiment.json").read_bytes()
            run_total, acceptance_total = await RunMetadata.all().count(), await Acceptance.all().count()
            await ExperimentCase.filter(case_id=case.case_id).update(phase="MATERIALIZED")
            await scheduler.materialize(lease, case.case_id)
            await scheduler.repair_inputs(await ExperimentCase.get(case_id=case.case_id))
            c.equal((await ExperimentCase.get(case_id=case.case_id)).phase, "READY")
            c.equal((root_run / "config.json").read_bytes(), saved_config)
            c.equal((root_run / "experiment.json").read_bytes(), saved_metadata)
            c.equal(await RunMetadata.all().count(), run_total)
            c.equal(await Acceptance.all().count(), acceptance_total)
            # Truncated/conflicting projections are preserved and block the group.
            (root_run / "experiment.json").write_bytes(b'{"truncated":')
            case.phase = "MATERIALIZED"
            await case.save(update_fields=["phase"])
            await scheduler.repair_inputs(case)
            blocked = await ExperimentCase.get(case_id=case.case_id)
            c.equal(blocked.phase, "BLOCKED")
            c.equal((root_run / "experiment.json").read_bytes(), b'{"truncated":')
            c.equal((await service.summary(actor, second["experiment_id"]))["status"], "RECOVERY_REQUIRED")
            await c.rejects_async(lambda: management.delete_dataset(actor, draft["dataset_id"]), "DATASET_IN_USE")
            c.equal(await run_repository.claim_next(lease), None)
            cancelled = await service.cancel(actor, second["experiment_id"])
            c.equal(cancelled["status"], "CANCELLING")
            await scheduler.tick(lease)
            c.equal((await service.summary(actor, second["experiment_id"]))["status"], "CANCELLED")
            saved = await RunMetadata.get(run_id=reserved)
            c.equal(saved.state, "CANCELLED")
            c.equal(saved.result_snapshot["timings"]["batch_elapsed_ms"], None)
            c.equal(saved.result_snapshot["counts"]["not_sent"], 1)
            c.equal((root_run / "experiment.json").read_bytes(), b'{"truncated":')
            await management.delete_dataset(actor, draft["dataset_id"])
            c.equal((await run_repository.snapshot(str(reserved)))["state"], "CANCELLED")
        # Creation is an all-or-nothing transaction, including request identity.
        before = await Dataset.all().count()
        calls = []

        def fail_second(bits):
            calls.append(bits)
            if len(calls) == 2:
                raise RuntimeError("injected generation failure")
            return 0

        try:
            await management.create_managed_datasets(actor, dict(request, client_request_id=str(uuid4()), counts=[1, 100]), random_bits=fail_second)
        except RuntimeError:
            pass
        c.equal(await Dataset.all().count(), before)
        # Concurrency uses real unique constraints and transaction retries.
        concurrent_request = dict(request, client_request_id=str(uuid4()), counts=[1])
        one, two = await asyncio.gather(management.create_managed_datasets(actor, concurrent_request), management.create_managed_datasets(actor, concurrent_request))
        c.equal(one["datasets"][0]["dataset_id"], two["datasets"][0]["dataset_id"])
        concurrent_selection = dict(selection, dataset_ids=[one["datasets"][0]["dataset_id"]])
        concurrent_preview = await service.preview(actor, concurrent_selection)
        concurrent_body = dict(concurrent_selection, client_request_id=str(uuid4()), preview_hash=concurrent_preview["preview_hash"])
        one_group, two_group = await asyncio.gather(service.create(actor, concurrent_body), service.create(actor, concurrent_body))
        c.equal(one_group["experiment_id"], two_group["experiment_id"])
        from unittest.mock import patch

        from app.business.pqc.domain.models import AttemptRecord, ExperimentGroup, RunContextRecord
        from tools.contracts.errors import ContractError

        with patch.object(catalog, "options", side_effect=RuntimeError("later capability unavailable")):
            c.equal((await service.create(actor, concurrent_body))["experiment_id"], one_group["experiment_id"])
        original_create = ExperimentCase.create
        groups_before, cases_before = await ExperimentGroup.all().count(), await ExperimentCase.all().count()

        async def interrupted_case(**kwargs):
            if kwargs["ordinal"] == 2:
                raise RuntimeError("injected group transaction interruption")
            return await original_create(**kwargs)

        with patch.object(ExperimentCase, "create", side_effect=interrupted_case):
            try:
                await service.create(actor, dict(concurrent_body, client_request_id=str(uuid4())))
            except RuntimeError:
                pass
        c.equal(await ExperimentGroup.all().count(), groups_before)
        c.equal(await ExperimentCase.all().count(), cases_before)
        drift = await datasets.generate(actor, 1, 99)
        drift_selection = dict(concurrent_selection, dataset_ids=[drift["dataset_id"]])
        drift_preview = await service.preview(actor, drift_selection)
        changed = [dict(drift["items"][0], amount_fen=drift["items"][0]["amount_fen"] + 1)]
        await datasets.replace_items(actor, drift["dataset_id"], changed)
        await c.rejects_async(lambda: service.create(actor, dict(drift_selection, client_request_id=str(uuid4()), preview_hash=drift_preview["preview_hash"])), "PREVIEW_STALE")
        c.equal((await Dataset.get(dataset_id=drift["dataset_id"])).state, "DRAFT")

        with SingleWorkerLease() as lease:
            planned = await ExperimentCase.filter(group_id=one_group["experiment_id"]).order_by("ordinal").first()
            run_count = await RunMetadata.all().count()
            with patch.object(Acceptance, "bulk_create", side_effect=RuntimeError("transaction crash")):
                try:
                    await scheduler.materialize(lease, planned.case_id)
                except RuntimeError:
                    pass
            c.equal(await RunMetadata.all().count(), run_count)
            c.equal((await ExperimentCase.get(case_id=planned.case_id)).phase, "PLANNED")
            c.equal((await ExperimentCase.get(case_id=planned.case_id)).planned_run_id, planned.planned_run_id)
            await scheduler.materialize(lease, planned.case_id)
            with patch.object(run_repository, "request_cancel_in_transaction", side_effect=ContractError("DB_UNAVAILABLE", "cancellation crash")):
                await c.rejects_async(lambda: service.cancel(actor, one_group["experiment_id"]), "DB_UNAVAILABLE")
            c.equal((await service.summary(actor, one_group["experiment_id"]))["cancel_requested_at"], None)
            await service.cancel(actor, one_group["experiment_id"])
            await scheduler.tick(lease)
            c.equal((await service.summary(actor, one_group["experiment_id"]))["status"], "CANCELLED")
            c.equal(await RunContextRecord.all().count(), 0)
            c.equal(await AttemptRecord.all().count(), 0)
        from app.business.pqc.experiments import projection

        categories = {
            "COMPLETED": "completed_count",
            "COMPLETED_WITH_REJECTIONS": "rejected_run_count",
            "FAILED": "failed_count",
            "CANCELLED": "cancelled_count",
            "RECOVERY_REQUIRED": "recovery_required_count",
            "RUNNING": "active_count",
            "QUEUED": "pending_count",
        }
        for state, category in categories.items():
            c.equal(projection.partition("READY", state), category)
        totals = dict.fromkeys(projection.COUNTS, 0)
        c.equal(projection.status(dict(totals, pending_count=1, cancelled_count=1), cancel_requested=False, started=True), "RUNNING")
        c.equal(projection.status(dict(totals, completed_count=1, cancelled_count=1), cancel_requested=False, started=True), "PARTIAL_CANCELLED")
        c.equal(projection.status(dict(totals, recovery_required_count=1), cancel_requested=True, started=True), "CANCELLED")
        from app.business.pqc.experiments.admission import set_accepting

        # A real 36-row persisted group proves server pagination does not depend
        # on the legacy recent-20 Run list. No execution is needed to read Cases.
        page_datasets = []
        for _ in range(9):
            response = await management.create_managed_datasets(actor, dict(request, client_request_id=str(uuid4()), counts=[1]))
            page_datasets.append(response["datasets"][0]["dataset_id"])
        page_selection = dict(selection, dataset_ids=page_datasets)
        page_preview = await service.preview(actor, page_selection)
        c.equal(page_preview["case_count"], 36)
        page_group = await service.create(actor, dict(page_selection, client_request_id=str(uuid4()), preview_hash=page_preview["preview_hash"]))
        first_page = await service.list_cases(actor, page_group["experiment_id"], 1, 20, results=True)
        last_page = await service.list_cases(actor, page_group["experiment_id"], 2, 20, results=True)
        c.equal((first_page["total"], last_page["total"]), (36, 36))
        c.equal([row["ordinal"] for row in first_page["items"] + last_page["items"]], list(range(1, 37)))
        c.equal(len({row["case_id"] for row in first_page["items"] + last_page["items"]}), 36)
        c.check(all(row["result"] is None for row in first_page["items"] + last_page["items"]))
        # Deletion races group publication under the same Dataset lock. Exactly
        # one action succeeds; no committed Group can reference a deleted batch.
        for deletion_first in (True, False):
            response = await management.create_managed_datasets(actor, dict(request, client_request_id=str(uuid4()), counts=[1]))
            uid = response["datasets"][0]["dataset_id"]
            race_selection = dict(selection, dataset_ids=[uid])
            race_preview = await service.preview(actor, race_selection)

            async def publish():
                return await service.create(actor, dict(race_selection, client_request_id=str(uuid4()), preview_hash=race_preview["preview_hash"]))

            async def remove():
                return await management.delete_dataset(actor, uid)

            operations = (remove, publish) if deletion_first else (publish, remove)
            outcomes = await asyncio.gather(*(operation() for operation in operations), return_exceptions=True)
            c.equal(sum(not isinstance(value, BaseException) for value in outcomes), 1)
            failures = [value for value in outcomes if isinstance(value, ContractError)]
            c.equal(len(failures), 1)
            c.check(failures[0].code in {"DATASET_IN_USE", "DATASET_DELETED"})
            row = await Dataset.get(dataset_id=uid)
            c.check(not row.deleted_at or not await ExperimentCase.filter(dataset_id=uid).exists())

        await scheduler.cancel_all_pending()
        c.equal((await service.create(actor, concurrent_body))["experiment_id"], one_group["experiment_id"], "Successful retry remains readable during stop")
        await c.rejects_async(lambda: service.create(actor, dict(concurrent_body, client_request_id=str(uuid4()))), "INVALID_STATE_TRANSITION")
        await set_accepting(True)
        from tests.experiments.http_checks import verify as verify_http
        from tests.experiments.redis_fixture import isolated_redis

        async with isolated_redis():
            try:
                await verify_http(c)
            except BaseException as error:
                print({"http_check_error": type(error).__name__, "message": str(error), "assertions": c.assertions}, flush=True)
                raise
        c.report("G02/G03/G05 isolated integration subset")
    finally:
        await fixtures.close_test_database()


if __name__ == "__main__":
    asyncio.run(main())
