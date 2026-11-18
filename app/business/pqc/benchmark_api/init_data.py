"""User-authorized benchmark menu and self-scoped operator grants."""

from app.system.services.init_helper import ensure_menu, ensure_role
from app.utils import DataScopeType

API_ROUTES = {
    "pqc.bench.options": ("get", "/api/pqc/v1/bench/options"),
    "pqc.bench.dataset.list": ("get", "/api/pqc/v1/bench/datasets"),
    "pqc.bench.dataset.create": ("post", "/api/pqc/v1/bench/datasets"),
    "pqc.bench.upload.create": ("post", "/api/pqc/v1/bench/dataset-uploads"),
    "pqc.bench.upload.chunk": ("put", "/api/pqc/v1/bench/dataset-uploads/{upload_id}/chunks/{index}"),
    "pqc.bench.upload.commit": ("post", "/api/pqc/v1/bench/dataset-uploads/{upload_id}/commit"),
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
    menus = ["pqc", "pqc_benchmark", "pqc_dashboard_cockpit"]
    await ensure_menu(
        menu_name="TLS 实验",
        route_name="pqc",
        route_path="/pqc",
        component="layout.base",
        icon="mdi:shield-key-outline",
        order=10,
        children=[
            {"menu_name": "TLS 实验", "route_name": "pqc_benchmark", "route_path": "/pqc/benchmark", "component": "view.pqc_benchmark", "order": 1},
            {"menu_name": "实验驾驶舱", "route_name": "pqc_dashboard_cockpit", "route_path": "/pqc/dashboard/cockpit", "component": "view.pqc_dashboard_cockpit", "order": 2},
        ],
    )
    await ensure_role(
        role_name="TLS 实验操作员",
        role_code="R_PQC_OPERATOR",
        role_desc="仅访问本人的 TLS 实验",
        home_route="pqc_benchmark",
        data_scope=DataScopeType.self_,
        menus=menus,
        apis=list(API_ROUTES),
    )
