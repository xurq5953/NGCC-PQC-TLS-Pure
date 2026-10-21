"""Framework discovery owns prefix/auth; shared registration is main-Agent only."""

from app.utils import BusinessModule, BusinessRouter

from .benchmark_api.init_data import init as init_permissions
from .features import LEGACY_HISTORY_ENABLED

routers = []
if LEGACY_HISTORY_ENABLED:
    from .business.control import router
    from .experiments.control import router as experiments_router

    routers.extend([BusinessRouter(router=router, prefix="/v1", auth="permission"), BusinessRouter(router=experiments_router, prefix="/v1", auth="permission")])


async def init() -> None:
    """Reconcile the authorized benchmark menu on the original application."""
    await init_permissions()


module = BusinessModule(
    init=init,
    name="pqc",
    title="完整链路实验",
    version="1.0.0",
    routers=routers,
)
