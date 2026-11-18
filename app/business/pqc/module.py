"""Framework discovery owns prefix/auth; shared registration is main-Agent only."""

from app.utils import BusinessModule

from .benchmark_api.init_data import init as init_permissions

# GET-only template quotas: independent per-IP buckets, shared across resource IDs.
# Creating/cancelling experiments and every other endpoint retain existing limits.
ENDPOINT_RATE_LIMITS = {
    "GET /api/pqc/v1/bench/datasets/{dataset_id:uuid}": (600, 60),
    "GET /api/pqc/v1/bench/experiments": (600, 60),
    "GET /api/pqc/v1/bench/experiments/{group_id:uuid}": (600, 60),
    "GET /api/pqc/v1/bench/experiments/{group_id:uuid}/samples": (600, 60),
}


async def init() -> None:
    """Reconcile the authorized benchmark menu on the original application."""
    await init_permissions()


module = BusinessModule(
    init=init,
    name="pqc",
    title="TLS 实验",
    version="1.0.0",
)
