"""Checkout waits for a verified email (build E26; the lead's choice, 1 Dec).

With "Verify later" (the Figma sign-up) a buyer can browse, fill her bag and save
pieces before verifying, but paying needs a verified email: her receipt goes there.
She is refused before anything is saved, so no piece is held and no payment starts.
"""

import pytest
from allauth.account.models import EmailAddress
from django.test import Client

from apps.money.payments.providers import fake_provider
from apps.shop.orders.exceptions import EmailNotVerifiedError
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import address_of, buyer, live_listing, place_order, post_order
from apps.users.accounts.tests.helpers import last_code, set_password, sign_up, verify

pytestmark = pytest.mark.django_db


def test_a_verified_buyer_can_pay() -> None:
    ada = buyer()

    order, _ = place_order(ada, shipping_address=address_of(ada))

    assert order.pk


def test_a_buyer_who_has_not_verified_her_email_is_refused() -> None:
    ada = buyer()
    EmailAddress.objects.filter(user=ada).update(verified=False)
    listing = live_listing()

    with pytest.raises(EmailNotVerifiedError):
        place_order(ada, listing, shipping_address=address_of(ada))

    assert not Order.objects.exists()
    assert fake_provider().payments == {}
    listing.refresh_from_db()
    assert listing.status == "live"


def test_an_account_with_no_email_on_record_is_refused() -> None:
    ada = buyer()
    EmailAddress.objects.filter(user=ada).delete()

    with pytest.raises(EmailNotVerifiedError):
        place_order(ada, shipping_address=address_of(ada))


def test_through_the_api_the_answer_says_what_to_do(client: Client) -> None:
    sign_up(client)
    set_password(client)
    from apps.users.accounts.models import User

    ada = User.objects.get()
    listing = live_listing()

    response = post_order(
        client,
        {
            "listing_ids": [str(listing.pk)],
            "payment_option": "pay_in_full",
            "delivery_choice": "buyer_courier",
            "shipping_address_id": str(address_of(ada).pk),
        },
    )

    assert response.status_code == 422
    assert response.json()["code"] == "email_not_verified"
    assert response.json()["detail"] == (
        "Verify your email before you pay. Enter the 6-digit code we sent you, "
        "or send a new code from your account."
    )

    verify(client, last_code())
    again = post_order(
        client,
        {
            "listing_ids": [str(listing.pk)],
            "payment_option": "pay_in_full",
            "delivery_choice": "buyer_courier",
            "shipping_address_id": str(address_of(ada).pk),
        },
        key="key-2",
    )
    assert again.status_code == 201
