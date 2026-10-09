"""Deterministic checks for the bank fault stimulus' RAW-clock delay helper."""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, call

import pytest


def _assignment(tree: ast.Module, name: str) -> ast.expr:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == name for target in node.targets):
            return node.value
    raise AssertionError(f"module assignment {name} is missing")


def _delay_helper(
    root: Path,
    time_module: SimpleNamespace,
    sleep: Callable[[float], Awaitable[None]],
) -> tuple[Callable[[], Awaitable[None]], ast.Module]:
    source = root / "tests/runs/bank_fault_entrypoint.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    helper = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "_await_curl_chunk_delay")
    chunk_delay = _assignment(tree, "_CHUNK_DELAY_SECONDS")
    assert isinstance(chunk_delay, ast.Constant) and isinstance(chunk_delay.value, (int, float))

    isolated_module = ast.Module(body=[helper], type_ignores=[])
    namespace: dict[str, Any] = {
        "time": time_module,
        "asyncio": SimpleNamespace(sleep=sleep),
        "_CHUNK_DELAY_SECONDS": float(chunk_delay.value),
    }
    exec(compile(ast.fix_missing_locations(isolated_module), str(source), "exec"), namespace)
    return cast(Callable[[], Awaitable[None]], namespace["_await_curl_chunk_delay"]), tree


def test_extracted_chunk_delay_advances_only_raw_clock_and_caps_sleep() -> None:
    root = Path(__file__).resolve().parents[2]
    raw_clock_id = object()
    raw_now = {"value": 100.0}
    clock_ids: list[object] = []
    sleeps: list[float] = []

    def clock_gettime(clock_id: object) -> float:
        clock_ids.append(clock_id)
        assert clock_id is raw_clock_id
        return raw_now["value"]

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        raw_now["value"] = round(raw_now["value"] + seconds, 10)

    def forbidden_monotonic() -> float:
        raise AssertionError("chunk delay must not consult MONOTONIC")

    time_module = SimpleNamespace(
        clock_gettime=clock_gettime,
        CLOCK_MONOTONIC_RAW=raw_clock_id,
        monotonic=forbidden_monotonic,
    )
    helper, tree = _delay_helper(root, time_module, fake_sleep)

    asyncio.run(helper())

    delay_value = _assignment(tree, "_CHUNK_DELAY_SECONDS")
    chunks_value = _assignment(tree, "_CHUNKS")
    assert isinstance(delay_value, ast.Constant) and delay_value.value == 25.1
    assert isinstance(chunks_value, ast.Constant) and chunks_value.value == 6
    client_tree = ast.parse((root / "app/business/pqc/transport/client.py").read_text(encoding="utf-8"))
    curl_timeout = _assignment(client_tree, "_CURL_TIMEOUT_S")
    assert isinstance(curl_timeout, ast.Constant) and curl_timeout.value == 120

    assert sleeps
    assert all(0 < seconds <= 1.0 for seconds in sleeps)
    assert sum(sleeps) == pytest.approx(25.1)
    assert len(clock_ids) == len(sleeps) + 2
    assert (chunks_value.value - 1) * delay_value.value == pytest.approx(125.5)
    assert (chunks_value.value - 1) * delay_value.value > curl_timeout.value


def test_extracted_chunk_delay_propagates_raw_clock_error_without_fallback() -> None:
    root = Path(__file__).resolve().parents[2]
    raw_clock_id = object()
    raw_clock = Mock(side_effect=(10.0, OSError("RAW clock read failed")))
    monotonic = Mock(side_effect=AssertionError("MONOTONIC fallback must not be used"))
    time_module = SimpleNamespace(
        clock_gettime=raw_clock,
        CLOCK_MONOTONIC_RAW=raw_clock_id,
        monotonic=monotonic,
    )

    async def unexpected_sleep(_seconds: float) -> None:
        raise AssertionError("sleep should not run after the RAW clock read fails")

    helper, _tree = _delay_helper(root, time_module, unexpected_sleep)

    with pytest.raises(OSError, match="RAW clock read failed"):
        asyncio.run(helper())

    assert raw_clock.call_args_list == [call(raw_clock_id), call(raw_clock_id)]
    monotonic.assert_not_called()
