"""Every email a customer gets, in the Figma frame (build E32b).

Figma "11 · Emails + WhatsApp" (export of 4 Dec): one frame for every email: the S
monogram and SAMWAB wordmark, the piece's photo, a small gold label, a serif heading,
a line or two, a dark button, rows of label and value, and a sand footer with the
logo, "Track an order · Returns · Concierge on WhatsApp" and "Passports only open on
... Samwab Luxury is not affiliated with any house whose pieces we sell." Each email
also has a preview line (the grey text after the subject in an inbox).
"""

from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import Client, override_settings
from django.utils import timezone

from apps.platform.core import emails as core_emails
from apps.shop.listings.models import DropLot
from apps.shop.listings.tests.helpers import make_live_listing
from apps.shop.listings.tests.test_drops import make_drop
from apps.shop.orders import courier
from apps.shop.orders import emails as order_emails
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import buyer, place_order, stripe_says
from apps.users.accounts.tests.helpers import make_staff
from apps.users.mailing_list import services as mailing_list
from apps.users.mailing_list import tokens
from apps.users.mailing_list.models import ListMember

pytestmark = pytest.mark.django_db

SITE = "https://samwabluxury.com"
CONFIRM_CONTEXT = {"confirm_url": SITE, "unsubscribe_url": SITE, "days": 7}


@pytest.fixture(autouse=True)
def _site(settings: Any) -> None:
    settings.FRONTEND_URL = SITE
    settings.MAILING_LIST_CONFIRM_URL = f"{SITE}/mailing-list/confirm/{{token}}"
    settings.MAILING_LIST_UNSUBSCRIBE_URL = f"{SITE}/mailing-list/unsubscribe/{{token}}"
    settings.MAILING_LIST_ONE_CLICK_URL = f"{SITE}/api/v1/mailing-list/one-click/{{token}}/"
    settings.DROP_PAGE_URL = f"{SITE}/drops/{{number}}"
    settings.ORDER_PAGE_URL = f"{SITE}/account/orders/{{order_id}}"


def html_of(message: Any) -> str:
    assert isinstance(message, EmailMultiAlternatives)
    [(html, kind)] = message.alternatives
    assert kind == "text/html"
    return str(html)


def assert_in_the_frame(message: Any, *, preheader: str) -> None:
    html, text = html_of(message), str(message.body)
    assert "SAMWAB" in html  # the wordmark beside the S monogram
    assert f'href="{SITE}"' in html
    assert "not affiliated with any house whose pieces we sell" in html
    assert "Passports only open on samwabluxury.com" in html
    assert f'href="{SITE}/account/orders"' in html  # footer: Track an order
    assert preheader in html  # the inbox preview line
    assert "SAMWAB Luxury, LLC" in text
    assert "samwabluxury.com" in text
    # The LLC's address on every email, so receipts carry it (the lead, 11 Dec).
    assert "1086 Sapphire Ln, Pingree Grove, IL 60140" in text
    assert "1086 Sapphire Ln, Pingree Grove, IL 60140" in html
    for part in (message.subject, text, html):
        assert "onrender" not in part


def paid_order(**fields: Any) -> Order:
    order, _ = place_order(buyer(), **fields)
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    return order


# ---------- Order confirmed (Figma Email 01) ----------


def test_the_order_confirmation_is_in_the_frame() -> None:
    order = paid_order()

    subject, text, html = order_emails.render_confirmation(order)

    message = EmailMultiAlternatives(subject, text, to=["ada@example.com"])
    message.attach_alternative(html, "text/html")
    assert_in_the_frame(message, preheader=f"Order {order.order_number}")
    assert f"Order {order.order_number}" in html
    assert "Your order is confirmed." in html
    assert "Book your courier" in html
    assert f'href="{SITE}/account/orders/{order.pk}"' in html


def test_the_confirmation_tells_her_to_book_her_courier() -> None:
    """Since E31 she books the courier on her order page: no more "we will be in touch"."""
    order = paid_order()

    _, text, html = order_emails.render_confirmation(order)

    assert "We will be in touch" not in text + html
    assert "Book your courier on your order page" in text


def test_the_tax_line_says_where(settings: Any) -> None:
    order = paid_order()
    Order.objects.filter(pk=order.pk).update(
        tax_minor=148_625,
        total_minor=order.subtotal_minor + 148_625,
        tax_region="US-IL",
        tax_rate=10.25,
    )
    order.refresh_from_db()

    _, text, html = order_emails.render_confirmation(order)

    assert "Sales tax · Illinois" in text
    assert "Sales tax · Illinois" in html


def test_the_pieces_photo_heads_the_email(monkeypatch: pytest.MonkeyPatch) -> None:
    order = paid_order()
    monkeypatch.setattr(
        core_emails, "photo_url", lambda piece: "https://res.cloudinary.com/x/kelly.jpg"
    )

    _, _, html = order_emails.render_confirmation(order)

    assert 'src="https://res.cloudinary.com/x/kelly.jpg"' in html


def test_no_photo_link_means_no_photo() -> None:
    """Photos stored on this server (local development) have no full web address."""
    order = paid_order()

    _, _, html = order_emails.render_confirmation(order)

    # Only the logo (E61) is an image; no photo of the piece.
    images = html.split("<img")[1:]
    assert images
    assert all("/brand/samwab-logo-horizontal-ink.png" in tag for tag in images)


# ---------- On its way ----------


def test_on_its_way_is_in_the_frame() -> None:
    order = paid_order()
    courier.book(
        order,
        by=order.buyer,
        carrier="DHL Express",
        tracking_number="1234567890",
        collection_at=timezone.now() + timedelta(days=1),
        agent_name="Tunde Bakare",
    )
    courier.hand_over(
        order, by=make_staff("x@samwab.com"), agent_name="Tunde Bakare", seal_number="S-1"
    )
    shipment = courier.outbound(order)
    assert shipment is not None

    subject, text, html = order_emails.render_shipped(shipment)

    message = EmailMultiAlternatives(subject, text, to=["ada@example.com"])
    message.attach_alternative(html, "text/html")
    assert_in_the_frame(message, preheader="handed to your courier")
    assert "Your order is on its way." in html
    assert "1234567890" in html
    assert "Filmed" in html


# ---------- The mailing list ----------


def test_the_list_confirmation_is_in_the_frame(client: Client) -> None:
    client.post(
        "/api/v1/mailing-list/", {"email": "bea@example.com"}, content_type="application/json"
    )

    [message] = mail.outbox
    html = html_of(message)
    assert_in_the_frame(message, preheader="see every drop 24 hours before everyone else")
    assert "Confirm you want the list." in html
    assert f'href="{SITE}/mailing-list/confirm/' in html  # the Confirm button
    assert f"{SITE}/mailing-list/confirm/" in message.body
    assert f"{SITE}/mailing-list/unsubscribe/" in message.body


def drop_with_lots() -> Any:
    drop = make_drop("upcoming", number=7, name="The Winter Drop")
    for number in (1, 2):
        DropLot.objects.create(drop=drop, listing=make_live_listing(), lot_number=number)
    return drop


def member(email: str = "ada@example.com") -> None:
    ListMember.objects.create(email=email, status="confirmed", confirmed_at=timezone.now())


def test_the_drop_email_is_in_the_frame() -> None:
    member()
    drop = drop_with_lots()

    from apps.shop.listings import services as listings

    listings.announce_drop(drop, by=make_staff("x@samwab.com"))

    [message] = mail.outbox
    html = html_of(message)
    assert_in_the_frame(message, preheader="List members get in 24 hours early")
    assert "Drop 07" in html or "Drop 7" in html
    assert "The Winter Drop" in html
    assert "See the drop" in html
    assert f'href="{SITE}/drops/7"' in html
    assert "You can buy from" in message.body
    assert "Everyone else from" in message.body
    assert "UTC" in message.body
    assert "2 pieces" in message.body


def test_drop_emails_carry_one_click_unsubscribe_headers() -> None:
    member()
    from apps.shop.listings import services as listings

    listings.announce_drop(drop_with_lots(), by=make_staff("x@samwab.com"))

    [message] = mail.outbox
    # The token carries the second it was signed, so read it back rather than
    # signing a second one (which can land in the next second and differ).
    header = message.extra_headers["List-Unsubscribe"]
    prefix = f"<{SITE}/api/v1/mailing-list/one-click/"
    assert header.startswith(prefix)
    assert header.endswith("/>")
    token = header.removeprefix(prefix).removesuffix("/>")
    assert tokens.email_from_unsubscribe(token) == "ada@example.com"
    assert message.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_one_click_unsubscribe_works_with_a_post_and_no_cookies() -> None:
    member()
    client = Client(enforce_csrf_checks=True)
    token = tokens.unsubscribe_token("ada@example.com")

    response = client.post(
        f"/api/v1/mailing-list/one-click/{token}/",
        data="List-Unsubscribe=One-Click",
        content_type="application/x-www-form-urlencoded",
    )

    assert response.status_code == 200
    assert ListMember.objects.get().status == "unsubscribed"


def test_one_click_twice_is_fine() -> None:
    member()
    token = tokens.unsubscribe_token("ada@example.com")
    client = Client()

    client.post(f"/api/v1/mailing-list/one-click/{token}/")
    response = client.post(f"/api/v1/mailing-list/one-click/{token}/")

    assert response.status_code == 200


def test_one_click_with_a_bad_link_changes_nothing() -> None:
    member()

    response = Client().post("/api/v1/mailing-list/one-click/nonsense/")

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_link"
    assert ListMember.objects.get().status == "confirmed"


def test_one_click_does_nothing_on_a_get() -> None:
    """Mail scanners open links; only the POST a mail app sends may unsubscribe."""
    member()
    token = tokens.unsubscribe_token("ada@example.com")

    response = Client().get(f"/api/v1/mailing-list/one-click/{token}/")

    assert response.status_code == 405
    assert ListMember.objects.get().status == "confirmed"


def test_one_click_is_not_in_the_api_schema(client: Client) -> None:
    schema = client.get("/api/v1/schema/?format=json").json()

    assert not [path for path in schema["paths"] if "one-click" in path]


def test_a_failed_list_email_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    member("ada@example.com")
    member("bisi@example.com")
    real = EmailMultiAlternatives.send

    def flaky(self: EmailMultiAlternatives, fail_silently: bool = False) -> int:
        if self.to == ["ada@example.com"]:
            raise ConnectionError("Resend is down")
        return real(self)

    monkeypatch.setattr(EmailMultiAlternatives, "send", flaky)

    sent, failed = mailing_list.email_members(
        "Hello",
        "mailing_list/drop",
        {"drop": drop_with_lots(), "drop_url": SITE, "early_hours": 24},
    )

    assert (sent, failed) == (1, 1)


# ---------- The footer's optional links ----------


def test_footer_hides_links_that_have_no_page_yet() -> None:
    html = core_emails.render(
        "mailing_list/confirm", {"confirm_url": SITE, "unsubscribe_url": SITE, "days": 7}
    )[1]

    assert "Concierge on WhatsApp" not in html
    assert ">Returns<" not in html


@override_settings(
    CONCIERGE_WHATSAPP_URL="https://wa.me/15555550123", RETURNS_PAGE_URL=f"{SITE}/returns"
)
def test_footer_shows_returns_and_concierge_once_set() -> None:
    html = core_emails.render(
        "mailing_list/confirm", {"confirm_url": SITE, "unsubscribe_url": SITE, "days": 7}
    )[1]

    assert 'href="https://wa.me/15555550123"' in html
    assert "Concierge on WhatsApp" in html
    assert f'href="{SITE}/returns"' in html


# ---------- Account emails share the frame ----------


def test_the_sign_up_code_email_shares_the_frame(client: Client) -> None:
    client.post(
        "/_allauth/browser/v1/auth/signup",
        data={"email": "cara@example.com"},
        content_type="application/json",
    )

    [message] = mail.outbox
    assert_in_the_frame(message, preheader="code to finish creating your Samwab account")
