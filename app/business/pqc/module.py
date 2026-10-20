"""Framework discovery owns prefix/auth; shared registration is main-Agent only."""

from app.utils import BusinessModule, BusinessRouter

from .business.control import router
from .experiments.control import router as experiments_router
from .init_data import init as init_permissions


async def init() -> None:
    """Explicit application startup reopens admission after seed reconciliation."""
    await init_permissions()
    from .experiments.admission import set_accepting

    await set_accepting(True)


module = BusinessModule(
    init=init,
    name="pqc",
    title="后量子模拟付款实验",
    version="1.0.0",
    routers=[BusinessRouter(router=router, prefix="/v1", auth="permission"), BusinessRouter(router=experiments_router, prefix="/v1", auth="permission")],
)
