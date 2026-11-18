"""Mount the TLS benchmark and its authenticated receiver."""

from app import fastapi_app

from .benchmark_api.control import router as control_router
from .benchmark_api.receiver import ReceiverBoundary
from .benchmark_api.receiver import router as receiver_router

fastapi_app.include_router(control_router)
fastapi_app.include_router(receiver_router)
app = ReceiverBoundary(fastapi_app)
