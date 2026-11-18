"""Configure and mount the standalone TLS benchmark API."""

from worker.pqc.runtime import configure

configure()

from app.business.pqc.entrypoint import app as app  # noqa: E402
