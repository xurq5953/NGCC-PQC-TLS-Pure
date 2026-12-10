from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from benchmark import network
from deploy.wsl import control
from tools.contracts.errors import ContractError


@pytest.mark.parametrize(
    ("action", "running", "order"),
    [
        ("start", False, ["network", "frontend", "start"]),
        ("start", True, ["network", "start"]),
        ("restart", True, ["network", "frontend", "stop", "start"]),
    ],
)
def test_start_initializes_network_first(monkeypatch: pytest.MonkeyPatch, action: str, running: bool, order: list[str]) -> None:
    calls: list[str] = []

    def prepare() -> dict[str, str]:
        calls.append("network")
        return {"helper_version": "network-lab-3"}

    def stage() -> nullcontext[None]:
        calls.append("frontend")
        return nullcontext()

    monkeypatch.setattr(network, "prepare_runtime", prepare)
    monkeypatch.setattr(control, "owner", lambda: {"pid": 1} if running else None)
    monkeypatch.setattr(control, "stage_frontend", stage)
    monkeypatch.setattr(control, "start", lambda: calls.append("start"))
    monkeypatch.setattr(control, "stop", lambda: calls.append("stop"))

    control.operate(action)

    assert calls == order


@pytest.mark.parametrize("action", ["start", "restart"])
def test_network_failure_blocks_service_changes(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    monkeypatch.setattr(network, "prepare_runtime", Mock(side_effect=ContractError("PROFILE_UNVERIFIED", "test helper unavailable")))
    service = Mock()
    monkeypatch.setattr(control, "stage_frontend", service)
    monkeypatch.setattr(control, "start", service)
    monkeypatch.setattr(control, "stop", service)

    with pytest.raises(RuntimeError, match="WSL 网络助手初始化失败"):
        control.operate(action)

    service.assert_not_called()
