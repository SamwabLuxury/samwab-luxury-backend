"""The fake photo service every sell-flow test can ask for (``service``)."""

from typing import Any

import pytest

from apps.intelligence.ml import client as ml_client
from apps.inventory.submissions.tests.helpers import CALLBACK, SECRET, FakeService


@pytest.fixture
def service(settings: Any, monkeypatch: pytest.MonkeyPatch) -> FakeService:
    settings.ML_SERVICE_URL = "https://ml.example.test"
    settings.ML_WEBHOOK_SECRET = SECRET
    settings.ML_CALLBACK_URL = CALLBACK
    # Past-sales pricing unless a test asks for the price job (build E53, test_price_job).
    settings.ML_PRICE_JOBS = False
    fake = FakeService()
    monkeypatch.setattr(ml_client, "transport", fake)
    monkeypatch.setattr(ml_client, "pinger", fake.pings.append)
    ml_client.forget_last_wake()
    return fake
