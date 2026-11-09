"""The three workflow pages remain accessible without legacy history enabled."""

import importlib
from unittest.mock import AsyncMock

import pytest
from fastapi.routing import APIRoute


def test_operator_grants_cover_authenticated_control_routes() -> None:
    seeds = importlib.import_module("app.business.pqc.benchmark_api.init_data")
    control = importlib.import_module("app.business.pqc.benchmark_api.control")
    mounted = {route.name: (next(iter(route.methods)).lower(), route.path) for route in control.router.routes if isinstance(route, APIRoute)}
    assert mounted == seeds.API_ROUTES


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize("payment", [True, False])
async def test_three_page_menu_and_home(monkeypatch, legacy, payment):
    seeds = importlib.import_module("app.business.pqc.benchmark_api.init_data")
    old_seeds = importlib.import_module("app.business.pqc.init_data")
    monkeypatch.setattr(seeds, "LEGACY_HISTORY_ENABLED", legacy)
    monkeypatch.setattr(seeds, "PAYMENT_ENABLED", payment)
    monkeypatch.setattr(old_seeds, "init", AsyncMock())
    menu = AsyncMock()
    role = AsyncMock()
    monkeypatch.setattr(seeds, "ensure_menu", menu)
    monkeypatch.setattr(seeds, "ensure_role", role)
    await seeds.init()
    children = menu.call_args.kwargs["children"]
    assert [(item["menu_name"], item["route_name"], item["order"]) for item in children] == [
        *([("模拟付款工作台", "pqc_payment_workbench", 0)] if payment else []),
        ("TLS 设置" if payment else "通用实验", "pqc_benchmark", 1),
        ("实验驾驶舱", "pqc_dashboard_cockpit", 2),
    ]
    assert role.call_args.kwargs["home_route"] == ("pqc_payment_workbench" if payment else "pqc_benchmark")
    assert set(role.call_args.kwargs["menus"]) == {"pqc", *(item["route_name"] for item in children)}
    assert set(seeds.API_ROUTES).issubset(role.call_args.kwargs["apis"])
