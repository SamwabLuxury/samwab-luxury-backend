"""Build E37: public answers say how long caches may keep them.

The same answer for everyone: ``public`` for a short time. An answer that depends
on who asks: ``private, no-cache``. Errors, other methods and anything with a cookie:
never marked public.
"""

from typing import Any

import pytest
from django.test import Client

from apps.inventory.catalog.tests.helpers import make_brand
from apps.inventory.passports.tests.helpers import a_piece, verified
from apps.platform.core.api.caching import public_cache_control
from apps.shop.listings.tests.helpers import make_live_listing

pytestmark = pytest.mark.django_db

SHOP = "public, max-age=30, stale-while-revalidate=60"
CATALOG = "public, max-age=300, stale-while-revalidate=600"
PASSPORT = "public, max-age=60, stale-while-revalidate=120"


def cache_of(response: Any) -> str:
    return str(response.get("Cache-Control", ""))


def test_the_header_is_written_one_way() -> None:
    assert public_cache_control(30) == SHOP


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api/v1/listings/", SHOP),
        ("/api/v1/listings/facets/", SHOP),
        ("/api/v1/drops/", SHOP),
        ("/api/v1/drops/?phase=closed", SHOP),
        ("/api/v1/brands/", CATALOG),
        ("/api/v1/categories/", CATALOG),
        ("/api/v1/product-models/", CATALOG),
        ("/api/v1/delivery-choices/", CATALOG),
    ],
)
def test_answers_the_same_for_everyone_are_public(client: Client, path: str, expected: str) -> None:
    make_live_listing()

    response = client.get(path)

    assert response.status_code == 200
    assert cache_of(response) == expected
    assert not response.cookies


def test_a_passport_is_public_for_a_minute(client: Client) -> None:
    passport = verified(a_piece())

    response = client.get(f"/api/v1/passports/{passport.public_code}/")

    assert response.status_code == 200
    assert cache_of(response) == PASSPORT


def test_head_is_public_too(client: Client) -> None:
    make_brand("Hermès")

    assert cache_of(client.head("/api/v1/brands/")) == CATALOG


def test_a_logged_in_reader_gets_the_same_public_answer(client: Client) -> None:
    from apps.users.addresses.tests.helpers import make_user

    client.force_login(make_user())

    response = client.get("/api/v1/listings/")

    assert cache_of(response) == SHOP


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/passports/NOTACODE/",  # 404
        "/api/v1/listings/?price_max=lots",  # 400
        "/api/v1/drops/?phase=someday",  # 400
    ],
)
def test_errors_are_never_public(client: Client, path: str) -> None:
    response = client.get(path)

    assert response.status_code in (400, 404)
    assert "public" not in cache_of(response)


def test_answers_that_depend_on_who_asks_stay_private(client: Client) -> None:
    listing = make_live_listing()

    for path in (
        f"/api/v1/listings/{listing.pk}/",
        "/api/v1/legal-documents/",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert cache_of(response) == "private, no-cache", path
        assert "Cookie" in str(response["Vary"]), path


def test_a_missing_private_answer_is_not_cached_publicly(client: Client) -> None:
    response = client.get("/api/v1/drops/999/")

    assert response.status_code == 404
    assert "public" not in cache_of(response)


def test_other_methods_are_left_alone(client: Client) -> None:
    response = client.post("/api/v1/brands/", {})

    assert response.status_code == 405
    assert "public" not in cache_of(response)


def test_signed_in_answers_are_not_marked(client: Client) -> None:
    from apps.users.addresses.tests.helpers import make_user

    client.force_login(make_user())

    assert "public" not in cache_of(client.get("/api/v1/me/"))
