"""Persisted Attempt recovery retains timestamp precision and immutability."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from app.business.pqc.business import repository as business
from app.business.pqc.business.interfaces import ControlActor
from app.business.pqc.domain import service as datasets
from app.business.pqc.domain.models import Acceptance, AttemptRecord
from app.business.pqc.orchestration import repository as orchestration

# Import the isolated test runtime before application models initialize.
from tests.business.pqc import fixtures
from tests.business.pqc.test_factory import make_attempt, make_run_config
from tools.contracts.errors import ContractError
from worker.pqc import legacy_engine as engine


def _shanghai_timestamp(utc_timestamp: str) -> str:
    parsed = datetime.fromisoformat(utc_timestamp.replace("Z", "+00:00"))
    return parsed.astimezone(ZoneInfo("Asia/Shanghai")).isoformat(timespec="microseconds")


def _later_utc_microsecond(utc_timestamp: str) -> str:
    parsed = datetime.fromisoformat(utc_timestamp.replace("Z", "+00:00"))
    return (parsed + timedelta(microseconds=1)).isoformat(timespec="microseconds").replace("+00:00", "Z")


def test_attempt_timestamp_none_and_zero_microsecond_round_trip() -> None:
    assert business._attempt_timestamp(None) is None

    whole_second = datetime(2026, 10, 3, 8, 9, 10)
    encoded = business._attempt_timestamp(whole_second)

    assert encoded == "2026-10-03T08:09:10.000000+08:00"
    assert business._timestamp_key(encoded) == business._timestamp_key(whole_second)


@pytest.mark.asyncio
async def test_sent_attempt_microseconds_survive_snapshot_and_close_pending_recovery() -> None:
    await fixtures.open_test_database("attempt_timestamp_" + uuid4().hex)
    try:
        actor = ControlActor("attempt-recovery-" + uuid4().hex[:16], True)
        draft = await datasets.generate(actor, 2, 0xA771)
        frozen = await datasets.freeze_dataset(actor, draft["dataset_id"])
        run = await business.create_run(actor, make_run_config(frozen))
        for state in ("PREFLIGHT", "PREPARING", "RUNNING"):
            await business.set_run_state(run["run_id"], state)

        started_utc = "2026-10-02T23:59:59.123456Z"
        first_payment, second_payment = frozen["items"]
        attempt = make_attempt(run["run_id"], [first_payment["payment_id"]], state="SENT")
        attempt["started_at"] = started_utc
        persisted = await business.record_attempt(run["run_id"], attempt)

        expected_public_time = _shanghai_timestamp(started_utc)
        assert persisted["started_at"] == expected_public_time
        row = await AttemptRecord.get(attempt_id=persisted["attempt_id"])
        expected_database_time = datetime.fromisoformat(expected_public_time).replace(tzinfo=None)
        assert row.started_at.tzinfo is None
        assert row.started_at == expected_database_time

        before_recovery = await orchestration.snapshot(run["run_id"])
        snapshot_attempt = next(value for value in before_recovery["attempts"] if value["attempt_id"] == persisted["attempt_id"])
        assert snapshot_attempt["state"] == "SENT"
        assert snapshot_attempt["started_at"] == expected_public_time

        changed_time = dict(
            snapshot_attempt,
            state="UNKNOWN",
            ended_at="2026-10-03T00:00:00.000001Z",
            reason_code="RECOVERY_REQUIRED",
            http_status=None,
            started_at=_later_utc_microsecond(started_utc),
        )
        with pytest.raises(ContractError) as changed_time_error:
            await business.finish_attempt(run["run_id"], persisted["attempt_id"], changed_time)
        assert changed_time_error.value.code == "CONTENT_CONFLICT"

        changed_identity = dict(changed_time, started_at=started_utc, packet_id=str(uuid4()))
        with pytest.raises(ContractError) as changed_identity_error:
            await business.finish_attempt(run["run_id"], persisted["attempt_id"], changed_identity)
        assert changed_identity_error.value.code == "CONTENT_CONFLICT"

        still_sent = await AttemptRecord.get(attempt_id=persisted["attempt_id"])
        assert still_sent.state == "SENT"
        assert still_sent.started_at == expected_database_time

        await engine.close_pending(run["run_id"], "RECOVERY_REQUIRED")

        recovered = await orchestration.snapshot(run["run_id"])
        recovered_attempt = next(value for value in recovered["attempts"] if value["attempt_id"] == persisted["attempt_id"])
        assert recovered_attempt["state"] == "UNKNOWN"
        assert recovered_attempt["reason_code"] == "RECOVERY_REQUIRED"
        assert recovered_attempt["started_at"] == expected_public_time
        assert recovered_attempt["ended_at"] is not None

        repeated_terminal = await business.finish_attempt(run["run_id"], persisted["attempt_id"], recovered_attempt)
        assert repeated_terminal == recovered_attempt

        outcomes = {value["payment_id"]: value["state"] for value in recovered["items"]}
        assert outcomes[first_payment["payment_id"]] == "UNKNOWN"
        assert outcomes[second_payment["payment_id"]] == "NOT_SENT"
        persisted_after_recovery = await AttemptRecord.get(attempt_id=persisted["attempt_id"])
        assert persisted_after_recovery.state == "UNKNOWN"
        assert persisted_after_recovery.started_at == expected_database_time
        assert business._timestamp_key(recovered_attempt["ended_at"]) == business._timestamp_key(persisted_after_recovery.ended_at)
        assert await Acceptance.filter(run_id=run["run_id"], state="PENDING").count() == 0
    finally:
        await fixtures.close_test_database()
