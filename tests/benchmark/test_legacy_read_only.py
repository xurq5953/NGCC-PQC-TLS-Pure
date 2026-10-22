"""Legacy mutations cannot alter historical data after migration to bench-1."""

import importlib
import json
from types import SimpleNamespace
from uuid import UUID

import pytest

from tools.contracts.errors import ContractError


@pytest.mark.parametrize("payment", [True, False])
@pytest.mark.parametrize("module,name,argument", [
    ("business", "create_datasets", "body"),
    ("business", "delete_dataset", "dataset_id"),
    ("business", "generate", "body"),
    ("business", "freeze", "dataset_id"),
    ("experiments", "create", "body"),
    ("experiments", "cancel", "experiment_id"),
    ("orchestration", "create_run", "body"),
    ("orchestration", "cancel_run", "run_id"),
])
async def test_legacy_mutations_reject_before_accessing_data(monkeypatch, payment, module, name, argument):
    support = importlib.import_module("app.business.pqc.control_support")
    monkeypatch.setattr(support, "PAYMENT_ENABLED", payment)
    control = importlib.import_module(f"app.business.pqc.{module}.control")
    operation = getattr(control, name)
    # Deliberately no database/model fixture. Any old mutation would fail here.
    kwargs = {argument: None if argument == "body" else UUID("11111111-1111-4111-8111-111111111111")}
    response = await operation(**kwargs, user=SimpleNamespace(id=42))
    body = json.loads(response.body)
    assert body["data"]["errorCode"] == "LEGACY_READ_ONLY"
    assert body["data"]["route"] == ("/pqc/payment/workbench" if payment else "/pqc/benchmark")
    with pytest.raises(ContractError):
        await operation(**kwargs, user=None)
