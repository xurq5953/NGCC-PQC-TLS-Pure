"""Pure tests for the live gate's process-local control-request budget."""

from __future__ import annotations

import math
import threading

import pytest

from tests.runs.fixtures import GateSetupError, _ControlRequestBudget


class FakeClock:
    def __init__(self) -> None:
        self._now = 0.0
        self._lock = threading.Lock()

    def monotonic(self) -> float:
        with self._lock:
            return self._now

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self._now = math.nextafter(self._now + seconds, math.inf)

    def advance(self, seconds: float) -> None:
        self.sleep(seconds)


def test_reserved_slot_is_single_use() -> None:
    budget = _ControlRequestBudget()
    slot = budget.reserve_slots(1)[0]

    budget.consume_reserved(slot)
    with pytest.raises(GateSetupError, match="CONTROL_RATE_SLOT_REUSED"):
        budget.consume_reserved(slot)


def test_two_reserved_slots_can_be_consumed_concurrently() -> None:
    budget = _ControlRequestBudget()
    slots = budget.reserve_slots(2)
    barrier = threading.Barrier(2)
    consumed: list[int] = []
    failures: list[BaseException] = []

    def consume(index: int) -> None:
        try:
            barrier.wait(timeout=2)
            budget.consume_reserved(slots[index])
            consumed.append(index)
        except BaseException as error:
            failures.append(error)

    threads = [threading.Thread(target=consume, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)

    assert all(not thread.is_alive() for thread in threads)
    assert failures == []
    assert sorted(consumed) == [0, 1]


def test_expired_and_foreign_slots_are_rejected() -> None:
    clock = FakeClock()
    budget = _ControlRequestBudget(monotonic=clock.monotonic, sleep=clock.sleep)
    slot = budget.reserve_slots(1)[0]
    clock.advance(10.0)

    with pytest.raises(GateSetupError, match="CONTROL_RATE_SLOT_EXPIRED"):
        budget.consume_reserved(slot)
    with pytest.raises(GateSetupError, match="CONTROL_RATE_SLOT_REUSED"):
        budget.consume_reserved(slot)
    with pytest.raises(GateSetupError, match="CONTROL_RATE_SLOT_UNKNOWN"):
        _ControlRequestBudget(monotonic=clock.monotonic, sleep=clock.sleep).consume_reserved(slot)


def test_bucket_refills_at_the_fixed_rate_with_short_wait_slices() -> None:
    clock = FakeClock()
    budget = _ControlRequestBudget(monotonic=clock.monotonic, sleep=clock.sleep)
    budget.reserve_slots(2)

    budget.reserve_slots(1)

    assert 1.25 <= clock.monotonic() <= 1.35
