"""User-authorized benchmark menu and self-scoped operator grants."""

from app.system.services.init_helper import ensure_menu, ensure_role
from app.utils import DataScopeType

from ..features import LEGACY_HISTORY_ENABLED, PAYMENT_ENABLED

API_ROUTES = {
    "pqc.bench.options": ("get", "/api/pqc/v1/bench/options"),
    "pqc.bench.dataset.list": ("get", "/api/pqc/v1/bench/datasets"),
    "pqc.bench.dataset.create": ("post", "/api/pqc/v1/bench/datasets"),
    "pqc.bench.dataset.get": ("get", "/api/pqc/v1/bench/datasets/{dataset_id}"),
    "pqc.bench.dataset.delete": ("delete", "/api/pqc/v1/bench/datasets/{dataset_id}"),
    "pqc.bench.preview": ("post", "/api/pqc/v1/bench/preview"),
    "pqc.bench.create": ("post", "/api/pqc/v1/bench/experiments"),
    "pqc.bench.list": ("get", "/api/pqc/v1/bench/experiments"),
    "pqc.bench.get": ("get", "/api/pqc/v1/bench/experiments/{group_id}"),
    "pqc.bench.samples": ("get", "/api/pqc/v1/bench/experiments/{group_id}/samples"),
    "pqc.bench.cancel": ("post", "/api/pqc/v1/bench/experiments/{group_id}/cancel"),
}


async def init() -> None:
    menus = ["pqc", "pqc_benchmark"]
    apis: list[tuple[str, str] | str] = list(API_ROUTES)
    if LEGACY_HISTORY_ENABLED:
        from ..init_data import API_ROUTES as legacy_routes
        from ..init_data import init as init_legacy

        await init_legacy()
        menus.extend(["pqc_payment_workbench", "pqc_dashboard_cockpit"])
        apis.extend(legacy_routes)
    await ensure_menu(
        menu_name="完整链路实验",
        route_name="pqc",
        route_path="/pqc",
        component="layout.base",
        icon="mdi:shield-key-outline",
        order=10,
        children=[{"menu_name": "通用实验", "route_name": "pqc_benchmark", "route_path": "/pqc/benchmark", "component": "view.pqc_benchmark", "order": 0}],
    )
    if PAYMENT_ENABLED and "pqc_payment_workbench" not in menus:
        # The optional wrapper uses only the benchmark APIs and the shared view.
        await ensure_menu(
            menu_name="完整链路实验",
            route_name="pqc",
            route_path="/pqc",
            component="layout.base",
            icon="mdi:shield-key-outline",
            order=10,
            children=[{"menu_name": "模拟指令确认", "route_name": "pqc_payment_workbench", "route_path": "/pqc/payment/workbench", "component": "view.pqc_payment_workbench", "order": 1}],
        )
        menus.append("pqc_payment_workbench")
    await ensure_role(
        role_name="完整链路实验操作员", role_code="R_PQC_OPERATOR", role_desc="owner隔离的完整链路实验与可选历史", home_route="pqc_benchmark", data_scope=DataScopeType.self_, menus=menus, apis=apis
    )
