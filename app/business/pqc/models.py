"""Optional legacy model bridge; benchmark storage has no ORM models."""

from .features import LEGACY_HISTORY_ENABLED

__all__ = []
if LEGACY_HISTORY_ENABLED:
    from .domain.models import (
        Acceptance,
        AttemptRecord,
        Dataset,
        DatasetCreationRequest,
        ExperimentAdmission,
        ExperimentCase,
        ExperimentGroup,
        PaymentItem,
        RunContextRecord,
        RunEventRecord,
        RunMetadata,
    )

    __all__ = [
        "Acceptance",
        "AttemptRecord",
        "Dataset",
        "DatasetCreationRequest",
        "ExperimentAdmission",
        "ExperimentCase",
        "ExperimentGroup",
        "PaymentItem",
        "RunContextRecord",
        "RunEventRecord",
        "RunMetadata",
    ]
