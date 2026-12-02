"""The place on the sales tax line in words ("Sales tax · New York"), build E29."""

import pytest

from apps.shop.orders.tax_places import US_STATES, place_name


@pytest.mark.parametrize(
    ("region", "words"),
    [
        ("US-IL", "Illinois"),
        ("US-NY", "New York"),
        ("US-DC", "District of Columbia"),
        ("US-PR", "Puerto Rico"),
        ("US", "United States"),
    ],
)
def test_us_places_are_named_in_words(region: str, words: str) -> None:
    assert place_name(region) == words


def test_every_state_and_dc_has_a_name() -> None:
    assert len(US_STATES) >= 51  # 50 states and the District of Columbia


def test_a_place_without_a_name_here_is_given_as_its_code() -> None:
    """Only US sales tax is charged today; anything else still shows something true."""
    assert place_name("CA-ON") == "CA-ON"
    assert place_name("GB") == "GB"
