"""Shared test setup for every app."""

from pathlib import Path
from typing import Any

import pytest
from django.core.cache import cache


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    """allauth counts login and sign-up attempts in the cache. Start every test at zero."""
    cache.clear()


@pytest.fixture(autouse=True)
def _uploads_in_a_temporary_folder(settings: Any, tmp_path: Path) -> None:
    """Uploaded photos go to a folder deleted after each test, never into the project."""
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture(autouse=True)
def _empty_fake_payment_provider() -> None:
    """Every test starts with no payments at the fake provider."""
    from apps.money.payments.providers import fake_provider

    fake_provider().reset()


@pytest.fixture(autouse=True)
def _new_address_check_off(settings: Any) -> None:
    """E60's "confirm it's you for a new address" is tested in its own file; elsewhere
    tests sign in with ``force_login``, which proves nothing, so it is off by default."""
    settings.NEW_ADDRESS_NEEDS_PROOF = False
