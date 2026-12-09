"""The reference set the photo service builds its index from (build E40):
``GET /internal/ml/reference-photos/``, signed with the path and query."""

from typing import Any

import pytest
from django.test import Client

from apps.intelligence.ml.client import sign
from apps.inventory.catalog.tests.helpers import make_brand, make_category, make_product_model
from apps.inventory.passports.tests.helpers import verified
from apps.inventory.pieces.models import Media, Piece
from apps.inventory.pieces.tests.helpers import make_piece

pytestmark = pytest.mark.django_db

URL = "/internal/ml/reference-photos/"
SECRET = "ref-secret"  # noqa: S105 (a test value)


@pytest.fixture(autouse=True)
def _secret(settings: Any) -> None:
    settings.ML_WEBHOOK_SECRET = SECRET


def photo(piece: Piece, kind: str = "listing", order: int = 1) -> Media:
    return Media.objects.create(
        piece=piece,
        kind=kind,
        file=f"pieces/{piece.pk}/{order}.jpg",
        sha256="a" * 64,
        width=2000,
        height=1500,
        sort_order=order,
    )


def get(client: Client, path: str = URL, secret: str = SECRET) -> Any:
    return client.get(path, headers={"X-Samwab-Signature": sign(path.encode(), secret)})


def test_only_listing_photos_of_verified_house_pieces_with_a_design(client: Client) -> None:
    design = make_product_model("Kelly 28", brand=make_brand("Hermès"), category=make_category())
    good = make_piece(product_model=design)
    verified(good)
    wanted = photo(good)
    photo(good, kind="condition", order=2)  # not a listing photo
    photo(make_piece(product_model=design))  # not verified
    no_design = make_piece(brand=design.brand, category=design.category)
    verified(no_design)
    photo(no_design)  # no design to learn from
    consigned = make_piece(product_model=design, source="consigned")
    verified(consigned)
    photo(consigned)  # not house stock

    response = get(client)

    assert response.status_code == 200
    body = response.json()
    assert [row["photo_id"] for row in body["results"]] == [str(wanted.pk)]
    row = body["results"][0]
    assert row["brand"] == "hermes"
    assert row["product_model"] == "kelly-28"
    assert row["category"] == "bags"
    assert row["piece_id"] == str(good.pk)
    assert row["url"].endswith(f"pieces/{good.pk}/1.jpg")
    assert row["sha256"] == "a" * 64


def test_it_pages_with_a_signed_cursor(client: Client) -> None:
    design = make_product_model()
    piece = make_piece(product_model=design)
    verified(piece)
    for order in range(1, 103):
        photo(piece, order=order)

    first = get(client).json()
    assert len(first["results"]) == 100
    next_path = f"{URL}?cursor={first['next']}"  # our paging hands back the cursor alone
    second = get(client, next_path).json()
    assert len(second["results"]) == 2


def test_unsigned_or_wrongly_signed_requests_find_nothing(client: Client) -> None:
    assert client.get(URL).status_code == 404
    assert get(client, secret="wrong").status_code == 404  # noqa: S106 (a test value)
    signed_elsewhere = client.get(
        URL + "?cursor=x", headers={"X-Samwab-Signature": sign(URL.encode(), SECRET)}
    )
    assert signed_elsewhere.status_code == 404


def test_without_a_shared_secret_nothing_is_served(client: Client, settings: Any) -> None:
    settings.ML_WEBHOOK_SECRET = ""
    assert (
        client.get(URL, headers={"X-Samwab-Signature": sign(URL.encode(), "")}).status_code == 404
    )
