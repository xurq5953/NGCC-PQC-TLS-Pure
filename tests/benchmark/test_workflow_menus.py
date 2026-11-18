"""The TLS workflow only grants the benchmark and results pages."""

import importlib
from unittest.mock import AsyncMock

from fastapi.routing import APIRoute


def test_operator_grants_cover_authenticated_control_routes() -> None:
    seeds = importlib.import_module("app.business.pqc.benchmark_api.init_data")
    control = importlib.import_module("app.business.pqc.benchmark_api.control")
    mounted = {route.name: (next(iter(route.methods)).lower(), route.path) for route in control.router.routes if isinstance(route, APIRoute)}
    assert mounted == seeds.API_ROUTES


async def test_tls_menu_and_operator_home(monkeypatch) -> None:
    seeds = importlib.import_module("app.business.pqc.benchmark_api.init_data")
    menu = AsyncMock()
    role = AsyncMock()
    monkeypatch.setattr(seeds, "ensure_menu", menu)
    monkeypatch.setattr(seeds, "ensure_role", role)
    await seeds.init()
    children = menu.call_args.kwargs["children"]
    assert [(item["menu_name"], item["route_name"], item["order"]) for item in children] == [
        ("TLS 实验", "pqc_benchmark", 1),
        ("实验驾驶舱", "pqc_dashboard_cockpit", 2),
    ]
    assert role.call_args.kwargs["home_route"] == "pqc_benchmark"
    assert set(role.call_args.kwargs["menus"]) == {"pqc", *(item["route_name"] for item in children)}
    assert set(role.call_args.kwargs["apis"]) == set(seeds.API_ROUTES)
