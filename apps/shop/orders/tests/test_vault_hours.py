"""The vault's hand-over hours for courier pickups (build E46; Figma "08b · Book your
courier"; the lead chose the Figma's hours, D130)."""

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.test import Client, override_settings

from apps.shop.orders import vault_hours
from apps.shop.orders.tests.helpers import ORDERS, buyer, place_order, stripe_says

pytestmark = pytest.mark.django_db

CHICAGO = ZoneInfo("America/Chicago")
FIGMA = {
    "mon": ["10:00", "18:00"],
    "tue": ["10:00", "18:00"],
    "wed": ["10:00", "18:00"],
    "thu": ["10:00", "18:00"],
    "fri": ["10:00", "18:00"],
    "sat": ["10:00", "14:00"],
    "sun": None,
}
hours = override_settings(VAULT_HANDOVER_HOURS=FIGMA, VAULT_TIMEZONE="America/Chicago")
# Thursday 19 Nov 2026, 15:20 in Chicago (the Figma's example).
THURSDAY_1520 = datetime(2026, 11, 19, 15, 20, tzinfo=CHICAGO)


def at(day: int, hour: int, minute: int = 0, year: int = 2026) -> datetime:
    return datetime(year, 11, day, hour, minute, tzinfo=CHICAGO)


# A week far ahead for bookings through the API: Fri 19 Nov 2032, Sun 21 Nov 2032.
FUTURE_FRIDAY_2PM = datetime(2032, 11, 19, 14, 0, tzinfo=CHICAGO)
FUTURE_FRIDAY_7PM = datetime(2032, 11, 19, 19, 0, tzinfo=CHICAGO)
FUTURE_SUNDAY_NOON = datetime(2032, 11, 21, 12, 0, tzinfo=CHICAGO)


@hours
def test_the_figma_hours_in_words() -> None:
    assert vault_hours.hours_text() == "Mon–Fri 10:00–18:00, Sat 10:00–14:00"


@hours
@pytest.mark.parametrize(
    ("moment", "open_"),
    [
        (at(20, 10), True),  # Friday opening
        (at(20, 17, 59), True),
        (at(20, 18), False),  # closing time itself: too late
        (at(20, 9, 59), False),
        (at(21, 13, 30), True),  # Saturday
        (at(21, 14), False),
        (at(22, 12), False),  # Sunday closed
    ],
)
def test_open_at(moment: datetime, open_: bool) -> None:
    assert vault_hours.is_open_at(moment) is open_


@hours
def test_the_next_open_days_skip_sunday() -> None:
    days = vault_hours.next_open_days(now=THURSDAY_1520)
    assert [(d.day.day, f"{d.opens_at:%H:%M}", f"{d.closes_at:%H:%M}") for d in days] == [
        (19, "10:00", "18:00"),  # today, still open
        (20, "10:00", "18:00"),
        (21, "10:00", "14:00"),
        (23, "10:00", "18:00"),
        (24, "10:00", "18:00"),
    ]
    after_closing = vault_hours.next_open_days(now=at(19, 18, 5))
    assert after_closing[0].day.day == 20


@hours
def test_the_figma_error_wording() -> None:
    assert vault_hours.outside_hours_message(at(19, 19), now=THURSDAY_1520) == (
        "It's 15:20 now. Today the vault hands over until 18:00."
    )
    assert vault_hours.outside_hours_message(at(22, 12), now=THURSDAY_1520) == (
        "The vault hands over Mon–Fri 10:00–18:00, Sat 10:00–14:00."
    )


def test_no_hours_means_any_time() -> None:
    assert vault_hours.hours_text() == ""
    assert vault_hours.is_open_at(at(22, 3)) is True


def paid_order() -> Any:
    who = buyer()
    order, _ = place_order(who)
    stripe_says(order, "succeeded")
    return who, order


def book(client: Client, order: Any, when: datetime, **extra: Any) -> Any:
    body = {"carrier": "FedEx", "collection_at": when.isoformat(), **extra}
    return client.put(f"{ORDERS}{order.pk}/courier/", body, content_type="application/json")


@hours
def test_booking_must_fit_the_hours(
    client: Client, django_capture_on_commit_callbacks: Any
) -> None:
    who, order = paid_order()
    client.force_login(who)

    late = book(client, order, FUTURE_FRIDAY_7PM)
    assert late.status_code == 422
    assert late.json()["code"] == "collection_outside_hours"
    assert late.json()["detail"] == "The vault hands over Mon–Fri 10:00–18:00, Sat 10:00–14:00."
    sunday = book(client, order, FUTURE_SUNDAY_NOON)
    assert sunday.json()["code"] == "collection_outside_hours"

    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        ok = book(
            client,
            order,
            FUTURE_FRIDAY_2PM,
            tracking_number="7781 2290 4410",
            agent_name="Daniel Reyes",
        )
    assert ok.status_code == 200, ok.content
    [copy] = mail.outbox
    assert copy.subject == f"Your courier booking for order {order.order_number}"
    assert "FedEx collects" in copy.body and "Fri 19 Nov, 14:00" in copy.body
    assert "check Daniel Reyes’s photo ID" in copy.body
    assert "7781 2290 4410" in copy.alternatives[0].content  # type: ignore[attr-defined]


@hours
def test_the_order_shows_the_hand_over(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    # A fixed Wednesday morning in Chicago, so the next five open days always hold a Saturday.
    # (On the real clock, from Saturday 14:00 to Monday they don't, and this test failed.)
    wednesday = datetime(2026, 12, 9, 17, 0, tzinfo=UTC)
    real = vault_hours.next_open_days
    monkeypatch.setattr(
        vault_hours,
        "next_open_days",
        lambda count=5, now=None: real(count, now or wednesday),
    )
    who, order = paid_order()
    client.force_login(who)
    body = client.get(f"{ORDERS}{order.pk}/").json()["hand_over"]
    assert body["vault"] == "Vault 1" and body["place"] == "Illinois"
    assert body["address"] is None  # the owners haven't given it yet (D130)
    assert body["timezone"] == "America/Chicago"
    assert body["hours"] == "Mon–Fri 10:00–18:00, Sat 10:00–14:00"
    from datetime import date

    days = [date.fromisoformat(day["date"]) for day in body["open_days"]]
    assert len(days) == 5 and days == sorted(days)
    assert all(day.weekday() != 6 for day in days)  # never a Sunday
    saturday = next(d for d in body["open_days"] if date.fromisoformat(d["date"]).weekday() == 5)
    closes = datetime.fromisoformat(saturday["closes_at"].replace("Z", "+00:00"))
    assert f"{closes.astimezone(CHICAGO):%H:%M}" == "14:00"


def test_no_hand_over_before_payment(client: Client) -> None:
    who = buyer()
    order, _ = place_order(who)
    client.force_login(who)
    assert client.get(f"{ORDERS}{order.pk}/").json()["hand_over"] is None
