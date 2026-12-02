"""The order's copy of the delivery address (build E29)."""

import json

import pytest

from apps.shop.orders import address_copy
from apps.users.addresses.tests.helpers import make_address

pytestmark = pytest.mark.django_db


def test_a_copy_reads_back_with_every_part() -> None:
    address = make_address(line2="", phone="+2348030000000")

    parts = address_copy.read(address_copy.write(address))

    assert parts == {
        "recipient_name": "Adaeze Obi",
        "line1": "12 Admiralty Way",
        "line2": "",
        "city": "Lagos",
        "region": "Lagos",
        "postal_code": "106104",
        "country": "NG",
        "phone": "+2348030000000",
    }


def test_letters_beyond_english_are_kept() -> None:
    address = make_address(recipient_name="Adébáyọ̀ Òkè", city="Ìbàdàn")

    parts = address_copy.read(address_copy.write(address))

    assert parts is not None
    assert parts["recipient_name"] == "Adébáyọ̀ Òkè"
    assert parts["city"] == "Ìbàdàn"


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "",
        "Adaeze Obi\n12 Admiralty Way\nLagos\nNG",  # before E29: plain lines
        "12345",  # JSON, but not an address
        json.dumps({"line1": "12 Admiralty Way"}),  # some parts missing
        json.dumps(["Adaeze Obi", "12 Admiralty Way"]),
    ],
)
def test_anything_that_is_not_a_full_copy_reads_as_none(stored: str | None) -> None:
    assert address_copy.read(stored) is None
