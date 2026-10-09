"""Framework discovery owns prefix/auth; shared registration is main-Agent only."""

from app.utils import BusinessModule, BusinessRouter

from .business.control import router
from .init_data import init

module = BusinessModule(
    init=init,
    name="pqc",
    title="后量子模拟付款实验",
    version="1.0.0",
    routers=[BusinessRouter(router=router, prefix="/v1", auth="permission")],
)
