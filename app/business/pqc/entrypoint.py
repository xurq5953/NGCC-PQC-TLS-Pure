"""Benchmark and optional legacy history on the existing framework app."""

from app import fastapi_app

from .benchmark_api.control import router as control_router
from .benchmark_api.receiver import ReceiverBoundary
from .benchmark_api.receiver import router as receiver_router
from .features import LEGACY_HISTORY_ENABLED

if LEGACY_HISTORY_ENABLED:
    from .legacy_entrypoint import app as application
else:
    application = fastapi_app

fastapi_app.include_router(control_router)
fastapi_app.include_router(receiver_router)
app = ReceiverBoundary(application)
