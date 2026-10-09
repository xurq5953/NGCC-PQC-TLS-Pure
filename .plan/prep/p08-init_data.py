"""Reviewable P08 menu/role seed proposal; not imported by the application."""

from app.system.services.init_helper import _route_key_index, ensure_menu, ensure_role
from app.utils import DataScopeType, log


API_ROUTES: dict[str, tuple[str, str]] = {
    "pqc.dataset.generate": ("post", "/api/v1/business/pqc/v1/datasets/generate"),
    "pqc.dataset.freeze": ("post", "/api/v1/business/pqc/v1/datasets/{dataset_id}/freeze"),
    "pqc.dataset.get": ("get", "/api/v1/business/pqc/v1/datasets/{dataset_id}"),
    "pqc.dataset.items": ("get", "/api/v1/business/pqc/v1/datasets/{dataset_id}/items"),
    "pqc.run.items": ("get", "/api/v1/business/pqc/v1/runs/{run_id}/items"),
    "pqc.run.list": ("get", "/api/v1/business/pqc/v1/runs"),
    "pqc.run.get": ("get", "/api/v1/business/pqc/v1/runs/{run_id}"),
    "pqc.run.result": ("get", "/api/v1/business/pqc/v1/runs/{run_id}/result"),
    "pqc.run.events": ("get", "/api/v1/business/pqc/v1/runs/{run_id}/events"),
    "pqc.capability.list": ("get", "/api/v1/business/pqc/v1/capabilities"),
    "pqc.run.create": ("post", "/api/v1/business/pqc/v1/runs"),
    "pqc.run.cancel": ("post", "/api/v1/business/pqc/v1/runs/{run_id}/cancel"),
    "pqc.run.artifacts": ("get", "/api/v1/business/pqc/v1/runs/{run_id}/artifacts"),
    "pqc.run.artifact": ("get", "/api/v1/business/pqc/v1/runs/{run_id}/artifacts/{artifact_id}"),
}
P06_ROUTE_KEYS = frozenset(
    (
        "pqc.dataset.generate", "pqc.dataset.freeze", "pqc.dataset.get", "pqc.dataset.items",
        "pqc.run.items", "pqc.run.list", "pqc.run.get", "pqc.run.result", "pqc.run.events",
    )
)


async def init() -> None:
    """Upsert the two pages and a self-scoped operator through official helpers."""
    await ensure_menu(
        menu_name="模拟付款实验",
        route_name="pqc",
        route_path="/pqc",
        component="layout.base",
        icon="mdi:shield-key-outline",
        order=10,
        children=[
            {
                "menu_name": "模拟付款工作台",
                "route_name": "pqc_payment_workbench",
                "route_path": "/pqc/payment/workbench",
                "component": "view.pqc_payment_workbench",
                "order": 1,
            },
            {
                "menu_name": "实验驾驶舱",
                "route_name": "pqc_dashboard_cockpit",
                "route_path": "/pqc/dashboard/cockpit",
                "component": "view.pqc_dashboard_cockpit",
                "order": 2,
            },
        ],
    )
    mounted_routes = _route_key_index()
    complete = all(mounted_routes.get(name) == spec for name, spec in API_ROUTES.items())
    if not complete:
        # The original P01 application mounts only P06 control routes. It must
        # preserve a role's existing API set instead of clearing it partially.
        present = {name for name in API_ROUTES if name in mounted_routes}
        known_partial = present == P06_ROUTE_KEYS and all(
            mounted_routes[name] == API_ROUTES[name] for name in P06_ROUTE_KEYS
        )
        if known_partial:
            log.debug("PQC operator API seed deferred until the full control router is mounted")
        else:
            mismatched = [name for name, spec in API_ROUTES.items() if mounted_routes.get(name) != spec]
            log.warning(f"PQC operator API seed deferred: missing or mismatched route keys {mismatched}")
    await ensure_role(
        role_name="模拟付款实验操作员",
        role_code="R_PQC_OPERATOR",
        role_desc="模拟付款批次与实验控制",
        home_route="home",
        data_scope=DataScopeType.self_,
        menus=["pqc", "pqc_payment_workbench", "pqc_dashboard_cockpit"],
        apis=list(API_ROUTES) if complete else None,
    )
