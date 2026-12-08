"""Build E37: a bag's measurements, for the size guide on the piece page.

Staff fill five plain boxes on the piece's admin page (in cm); each writes one key
of ``attributes`` (``height_cm`` and so on), the keys the web app's size guide
reads. The lot record names them in words with "cm" after the number.
"""

from typing import Any

import pytest
from django.test import Client

from apps.inventory.catalog.models import Brand, Category
from apps.inventory.pieces.lot_record import Row, lot_record
from apps.inventory.pieces.models import Piece
from apps.inventory.pieces.tests.helpers import make_piece
from apps.inventory.pieces.tests.test_admin import ADMIN, boss_client, form, page  # noqa: F401
from apps.platform.audit.models import AuditEvent

pytestmark = pytest.mark.django_db

BOXES = ("length_cm", "height_cm", "depth_cm", "handle_drop_cm", "strap_drop_cm")


def registered(boss_client: Client, **fields: str) -> tuple[Piece, dict[str, str]]:  # noqa: F811
    """A piece made through the admin, and the form values to post its change page."""
    values = form(**fields)
    response = boss_client.post(f"{ADMIN}/add/", values)
    assert response.status_code == 302, page(response)
    values.update({"piecematerial_set-TOTAL_FORMS": "0", "piecematerial_set-INITIAL_FORMS": "0"})
    return Piece.objects.get(), values


# ---------- the admin boxes ----------


def test_the_page_shows_five_boxes_in_cm(boss_client: Client) -> None:  # noqa: F811
    html = page(boss_client.get(f"{ADMIN}/add/"))

    assert "Measurements, in cm (for the size guide on the piece page)" in html
    for box in BOXES:
        assert f'name="{box}"' in html
    assert "Handle drop (cm)" in html


def test_the_boxes_are_saved_into_the_attributes(boss_client: Client) -> None:  # noqa: F811
    piece, _ = registered(
        boss_client,
        attributes='{"hardware": "gold"}',
        length_cm="28",
        height_cm="22.5",
        depth_cm="10",
        handle_drop_cm="",
        strap_drop_cm="",
    )

    assert piece.attributes == {
        "hardware": "gold",
        "length_cm": 28,
        "height_cm": 22.5,
        "depth_cm": 10,
    }


def test_the_boxes_show_what_is_saved(boss_client: Client) -> None:  # noqa: F811
    piece = make_piece(attributes={"height_cm": 22, "strap_drop_cm": 40.5, "hardware": "gold"})

    html = page(boss_client.get(f"{ADMIN}/{piece.id}/change/"))

    assert 'name="height_cm" value="22"' in html
    assert 'name="strap_drop_cm" value="40.5"' in html


def test_emptying_a_box_removes_its_measurement(boss_client: Client) -> None:  # noqa: F811
    piece, values = registered(boss_client, height_cm="22", depth_cm="10")
    values.update(attributes='{"height_cm": 22, "depth_cm": 10}', height_cm="22", depth_cm="")

    response = boss_client.post(f"{ADMIN}/{piece.id}/change/", values)

    assert response.status_code == 302, page(response)
    piece.refresh_from_db()
    assert piece.attributes == {"height_cm": 22}


def test_a_change_is_recorded_in_the_audit_log(boss_client: Client) -> None:  # noqa: F811
    piece, values = registered(boss_client)
    values.update(height_cm="21")

    boss_client.post(f"{ADMIN}/{piece.id}/change/", values)

    event = AuditEvent.objects.filter(object_id=piece.pk, action="pieces.piece.changed").get()
    assert event.changes["attributes"] == {"from": {}, "to": {"height_cm": 21}}


@pytest.mark.parametrize(
    ("typed", "words"),
    [
        ("0", "greater than or equal to 0.1"),
        ("-3", "greater than or equal to 0.1"),
        ("501", "less than or equal to 500"),
        ("22.55", "no more than 1 decimal place"),
        ("tall", "Enter a number"),
    ],
)
def test_odd_measurements_are_refused(
    boss_client: Client,  # noqa: F811
    typed: str,
    words: str,
) -> None:
    response = boss_client.post(f"{ADMIN}/add/", form(height_cm=typed))

    assert words in page(response)
    assert not Piece.objects.exists()


def test_the_category_schema_still_applies(boss_client: Client) -> None:  # noqa: F811
    values = form(height_cm="22")
    Category.objects.filter(pk=values["category"]).update(
        attribute_schema={"type": "object", "additionalProperties": False, "properties": {}}
    )

    response = boss_client.post(f"{ADMIN}/add/", values)

    assert "height_cm" in page(response)
    assert not Piece.objects.exists()


def test_a_broken_attributes_box_keeps_its_own_error(boss_client: Client) -> None:  # noqa: F811
    response = boss_client.post(f"{ADMIN}/add/", form(attributes="[1, 2]", height_cm="22"))

    assert "Use a JSON object" in page(response)
    assert not Piece.objects.exists()


# ---------- the lot record ----------


def lot(attributes: Any) -> list[Row]:
    piece = Piece(
        brand=Brand(name="Hermès", slug="hermes"),
        category=Category(name="Bags", slug="bags"),
        attributes=attributes,
    )
    return lot_record(piece)[1:]


def test_measurements_read_in_words_with_cm() -> None:
    assert lot({"height_cm": 22, "length_cm": 28, "handle_drop_cm": 8.5}) == [
        {"label": "Handle drop", "value": "8.5 cm"},
        {"label": "Height", "value": "22 cm"},
        {"label": "Length", "value": "28 cm"},
    ]


def test_a_schema_title_still_wins() -> None:
    piece = Piece(
        brand=Brand(name="Hermès", slug="hermes"),
        category=Category(
            name="Bags",
            slug="bags",
            attribute_schema={"properties": {"height_cm": {"title": "Height, closed"}}},
        ),
        attributes={"height_cm": 22},
    )

    assert lot_record(piece)[1] == {"label": "Height, closed", "value": "22 cm"}


def test_a_measurement_typed_as_words_is_shown_as_typed() -> None:
    assert lot({"height_cm": "about 22"}) == [{"label": "Height cm", "value": "about 22"}]
