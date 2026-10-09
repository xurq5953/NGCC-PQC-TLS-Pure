"""Pure negative tests for recovery of committed, unanswered Run creates."""

from __future__ import annotations

import asyncio
import sys
import types
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest

from tests.runs import gates


class _FakeQuery:
    def __init__(
        self,
        name: str,
        rows: list[dict[str, Any]],
        calls: list[tuple[str, Any]],
        error: Exception | None,
    ) -> None:
        self.name = name
        self.rows = list(rows)
        self.calls = calls
        self.error = error

    def order_by(self, field: str) -> _FakeQuery:
        self.calls.append((f"{self.name}.order_by", field))
        return self

    def limit(self, count: int) -> _FakeQuery:
        self.calls.append((f"{self.name}.limit", count))
        self.rows = self.rows[:count]
        return self

    async def values(self, *fields: str) -> list[dict[str, Any]]:
        self.calls.append((f"{self.name}.values", fields))
        if self.error is not None:
            raise self.error
        return [{field: row.get(field) for field in fields} for row in self.rows]


def _install_fake_orm(
    monkeypatch: pytest.MonkeyPatch,
    *,
    users: list[dict[str, Any]] | None = None,
    runs: list[dict[str, Any]] | None = None,
    user_error: Exception | None = None,
    run_error: Exception | None = None,
) -> list[tuple[str, Any]]:
    """Install only the ORM import targets used by discovery; no app/DB setup."""
    calls: list[tuple[str, Any]] = []
    user_rows = list(users or [])
    run_rows = list(runs or [])

    def user_filter(**criteria: Any) -> _FakeQuery:
        calls.append(("User.filter", criteria))
        return _FakeQuery("User", user_rows, calls, user_error)

    def run_filter(**criteria: Any) -> _FakeQuery:
        calls.append(("RunMetadata.filter", criteria))
        return _FakeQuery("RunMetadata", run_rows, calls, run_error)

    package_names = (
        "app",
        "app.business",
        "app.business.pqc",
        "app.business.pqc.domain",
        "app.system",
    )
    modules: dict[str, types.ModuleType] = {}
    for name in package_names:
        package = types.ModuleType(name)
        package.__path__ = []  # type: ignore[attr-defined]
        modules[name] = package
    domain_models = types.ModuleType("app.business.pqc.domain.models")
    domain_models.RunMetadata = types.SimpleNamespace(filter=run_filter)  # type: ignore[attr-defined]
    system_models = types.ModuleType("app.system.models")
    system_models.User = types.SimpleNamespace(filter=user_filter)  # type: ignore[attr-defined]
    modules[domain_models.__name__] = domain_models
    modules[system_models.__name__] = system_models

    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    for name, module in modules.items():
        if "." in name:
            parent_name, child_name = name.rsplit(".", 1)
            setattr(modules[parent_name], child_name, module)

    return calls


def _actor(user_id: Any = 123, user_name: str = "p07u0123456789ab") -> types.SimpleNamespace:
    return types.SimpleNamespace(user_id=user_id, user_name=user_name)


def _run_id(value: int) -> str:
    return str(UUID(int=value))


def _run_row(run_id: Any, *, owner_id: str = "123", state: str = "QUEUED") -> dict[str, Any]:
    return {"run_id": run_id, "owner_id": owner_id, "state": state}


@pytest.fixture
def isolated_gate_run_ids() -> Iterator[None]:
    previous = set(gates._GATE_RUN_IDS)
    gates._GATE_RUN_IDS.clear()
    try:
        yield
    finally:
        gates._GATE_RUN_IDS.clear()
        gates._GATE_RUN_IDS.update(previous)


@pytest.mark.asyncio
async def test_recovers_a_committed_queued_run_after_create_response_was_lost(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
) -> None:
    known_id = _run_id(900)
    committed_id = _run_id(901)
    gates._GATE_RUN_IDS.add(known_id)
    actor = _actor()
    calls = _install_fake_orm(
        monkeypatch,
        users=[{"id": actor.user_id, "user_name": actor.user_name}],
        runs=[_run_row(UUID(committed_id))],
    )

    await gates._discover_owned_created_runs(actor)

    assert gates._GATE_RUN_IDS == {known_id, committed_id}
    assert calls == [
        ("User.filter", {"id": actor.user_id, "user_name": actor.user_name}),
        ("User.limit", 1),
        ("User.values", ("id", "user_name")),
        (
            "RunMetadata.filter",
            {"owner_id": str(actor.user_id), "state__in": ("QUEUED", *sorted(gates.ACTIVE))},
        ),
        ("RunMetadata.order_by", "run_id"),
        ("RunMetadata.limit", gates.MAX_TRACKED_GATE_RUNS + 1),
        ("RunMetadata.values", ("run_id", "owner_id", "state")),
    ]


@pytest.mark.asyncio
async def test_none_actor_skips_queries_and_preserves_known_records(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
) -> None:
    known_id = _run_id(902)
    gates._GATE_RUN_IDS.add(known_id)
    calls = _install_fake_orm(monkeypatch)

    await gates._discover_owned_created_runs(None)

    assert calls == []
    assert gates._GATE_RUN_IDS == {known_id}


@pytest.mark.parametrize("invalid_id", ("123", True, 0, -1, None))
@pytest.mark.asyncio
async def test_rejects_non_positive_or_non_integer_actor_id_before_querying(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
    invalid_id: Any,
) -> None:
    known_id = _run_id(903)
    gates._GATE_RUN_IDS.add(known_id)
    calls = _install_fake_orm(monkeypatch)

    with pytest.raises(gates.fixtures.GateSetupError) as caught:
        await gates._discover_owned_created_runs(_actor(user_id=invalid_id))

    assert caught.value.args == ("OWNED_RUN_DISCOVERY_ACTOR_INVALID",)
    assert calls == []
    assert gates._GATE_RUN_IDS == {known_id}


@pytest.mark.asyncio
async def test_rejects_database_actor_mismatch_without_changing_registry(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
) -> None:
    known_id = _run_id(904)
    gates._GATE_RUN_IDS.add(known_id)
    actor = _actor()
    calls = _install_fake_orm(
        monkeypatch,
        users=[{"id": actor.user_id, "user_name": "p07u9999999999"}],
        runs=[_run_row(_run_id(905))],
    )

    with pytest.raises(gates.fixtures.GateSetupError) as caught:
        await gates._discover_owned_created_runs(actor)

    assert caught.value.args == ("OWNED_RUN_DISCOVERY_ACTOR_MISMATCH",)
    assert not any(call[0].startswith("RunMetadata.") for call in calls)
    assert gates._GATE_RUN_IDS == {known_id}


@pytest.mark.parametrize(
    "bad_row",
    (
        _run_row(_run_id(907), owner_id="999"),
        _run_row(_run_id(908), state="COMPLETED"),
        _run_row("not-a-canonical-run-uuid"),
        _run_row("abcdef00-0000-0000-0000-000000000909".upper()),
    ),
    ids=("wrong-owner", "wrong-state", "malformed-uuid", "noncanonical-uuid"),
)
@pytest.mark.asyncio
async def test_rejects_any_invalid_row_without_partially_registering_prior_rows(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
    bad_row: dict[str, Any],
) -> None:
    known_id = _run_id(906)
    valid_but_uncommitted_to_registry = _run_id(910)
    gates._GATE_RUN_IDS.add(known_id)
    actor = _actor()
    _install_fake_orm(
        monkeypatch,
        users=[{"id": actor.user_id, "user_name": actor.user_name}],
        runs=[_run_row(valid_but_uncommitted_to_registry), bad_row],
    )

    with pytest.raises(gates.fixtures.GateSetupError) as caught:
        await gates._discover_owned_created_runs(actor)

    assert caught.value.args == ("OWNED_RUN_DISCOVERY_ROW_MISMATCH",)
    assert gates._GATE_RUN_IDS == {known_id}


@pytest.mark.asyncio
async def test_rejects_seventeen_discovered_rows_and_keeps_existing_registry(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
) -> None:
    known_id = _run_id(920)
    gates._GATE_RUN_IDS.add(known_id)
    actor = _actor()
    rows = [_run_row(_run_id(value)) for value in range(1000, 1017)]
    calls = _install_fake_orm(
        monkeypatch,
        users=[{"id": actor.user_id, "user_name": actor.user_name}],
        runs=rows,
    )

    with pytest.raises(gates.fixtures.GateSetupError) as caught:
        await gates._discover_owned_created_runs(actor)

    assert caught.value.args == ("OWNED_RUN_DISCOVERY_LIMIT",)
    assert ("RunMetadata.limit", 17) in calls
    assert gates._GATE_RUN_IDS == {known_id}


@pytest.mark.asyncio
async def test_rejects_discovery_whose_union_with_sixteen_known_ids_exceeds_limit(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
) -> None:
    known_ids = {_run_id(value) for value in range(930, 946)}
    gates._GATE_RUN_IDS.update(known_ids)
    actor = _actor()
    discovered_id = _run_id(946)
    _install_fake_orm(
        monkeypatch,
        users=[{"id": actor.user_id, "user_name": actor.user_name}],
        runs=[_run_row(discovered_id)],
    )

    with pytest.raises(gates.fixtures.GateSetupError) as caught:
        await gates._discover_owned_created_runs(actor)

    assert caught.value.args == ("OWNED_RUN_DISCOVERY_LIMIT",)
    assert gates._GATE_RUN_IDS == known_ids


@pytest.mark.parametrize("failing_query", ("user", "runs"))
@pytest.mark.asyncio
async def test_query_error_propagates_and_keeps_previously_known_ids(
    monkeypatch: pytest.MonkeyPatch,
    isolated_gate_run_ids: None,
    failing_query: str,
) -> None:
    known_id = _run_id(947)
    gates._GATE_RUN_IDS.add(known_id)
    actor = _actor()
    failure = RuntimeError(f"{failing_query} query unavailable")
    _install_fake_orm(
        monkeypatch,
        users=[{"id": actor.user_id, "user_name": actor.user_name}],
        runs=[_run_row(_run_id(948))],
        user_error=failure if failing_query == "user" else None,
        run_error=failure if failing_query == "runs" else None,
    )

    with pytest.raises(RuntimeError) as caught:
        await gates._discover_owned_created_runs(actor)

    assert caught.value is failure
    assert gates._GATE_RUN_IDS == {known_id}


class _RequestActor:
    def __init__(self, result: Any = None, error: BaseException | None = None) -> None:
        self.result = result
        self.error = error

    def request(self, method: str, route: str, body: dict[str, Any]) -> Any:
        assert method == "POST"
        assert route == "/runs"
        assert body["datasetId"] == "dataset-owned"
        if self.error is not None:
            raise self.error
        return self.result


def _run_inputs() -> tuple[dict[str, Any], dict[str, str]]:
    return (
        {"dataset_id": "dataset-owned", "dataset_digest": "a" * 64},
        {"algorithm_id": "ml-dsa", "parameter_set_id": "65", "implementation_id": "test-build"},
    )


@pytest.mark.parametrize("failure_kind", ("transport", "response-id"))
@pytest.mark.asyncio
async def test_unconfirmed_create_failure_marks_cleanup_blocked_even_without_known_run_ids(
    isolated_gate_run_ids: None,
    failure_kind: str,
) -> None:
    checks = gates.Checks("P07-G01")
    dataset, algorithm = _run_inputs()
    if failure_kind == "transport":
        failure: Exception = TimeoutError("response connection closed")
        actor = _RequestActor(error=failure)
        expected_code = None
    else:
        actor = _RequestActor(result=gates.fixtures.Reply(200, {"code": "0000", "msg": "success", "data": {"run_id": "invalid-run-id"}}))
        expected_code = "CREATED_RUN_ID_INVALID"

    with pytest.raises(Exception) as caught:
        await gates._new_run(checks, actor, dataset, algorithm, "tls-classical-v1")  # type: ignore[arg-type]

    if failure_kind == "transport":
        assert caught.value is failure
    else:
        assert isinstance(caught.value, gates.fixtures.GateSetupError)
        assert caught.value.args == (expected_code,)
    assert gates._GATE_RUN_IDS == set()
    assert checks.failures == ["P07-CLEANUP-BLOCKED create-outcome-unconfirmed"]


@pytest.mark.asyncio
async def test_gate_stop_after_successful_registration_does_not_mark_create_unconfirmed(
    isolated_gate_run_ids: None,
) -> None:
    checks = gates.Checks("P07-G01")
    dataset, algorithm = _run_inputs()
    registered_id = _run_id(949)
    actor = _RequestActor(
        result=gates.fixtures.Reply(
            200,
            {
                "code": "0000",
                "msg": "success",
                "data": {
                    "run_id": registered_id,
                    "state": "FAILED",
                    "config": {"dataset_digest": dataset["dataset_digest"], "packet_timeout_s": 120},
                },
            },
        )
    )

    with pytest.raises(gates.GateStop):
        await gates._new_run(checks, actor, dataset, algorithm, "tls-classical-v1")  # type: ignore[arg-type]

    assert gates._GATE_RUN_IDS == {registered_id}
    assert checks.failures == ["control API queued an owned Run bound to the immutable Dataset"]


@pytest.mark.parametrize(
    "failure_type",
    (asyncio.CancelledError, KeyboardInterrupt),
    ids=("async-cancel", "keyboard-interrupt"),
)
@pytest.mark.asyncio
async def test_baseexception_during_create_marks_cleanup_blocked_before_reraising(
    isolated_gate_run_ids: None,
    failure_type: type[BaseException],
) -> None:
    checks = gates.Checks("P07-G01")
    dataset, algorithm = _run_inputs()
    failure = failure_type("create interrupted")
    actor = _RequestActor(error=failure)

    with pytest.raises(BaseException) as caught:
        await gates._new_run(checks, actor, dataset, algorithm, "tls-classical-v1")  # type: ignore[arg-type]

    assert caught.value is failure
    assert gates._GATE_RUN_IDS == set()
    assert checks.failures == ["P07-CLEANUP-BLOCKED create-outcome-unconfirmed"]
