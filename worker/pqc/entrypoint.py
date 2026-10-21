"""Register P07 routes on the P05 boundary around the original application."""

from worker.pqc.runtime import configure

configure()

from app.business.pqc.entrypoint import app as app  # noqa: E402
from app.business.pqc.entrypoint import fastapi_app  # noqa: E402
from app.business.pqc.features import LEGACY_HISTORY_ENABLED  # noqa: E402

if LEGACY_HISTORY_ENABLED:
    from app.business.pqc.orchestration.bank_routes import router as bank_router
    from app.business.pqc.orchestration.control import router as control_router
    from app.business.pqc.orchestration.read_routes import router as read_router

    fastapi_app.include_router(bank_router)
    fastapi_app.include_router(control_router)
    fastapi_app.include_router(read_router)
