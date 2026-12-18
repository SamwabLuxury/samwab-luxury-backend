"""S13 "Finish payout setup" (build E58): the payout account, the card on file, the gate."""

import json
from typing import Any

import pytest
from django.test import Client

from apps.money.payments.exceptions import PaymentProviderError
from apps.money.payments.models import PayoutSetup
from apps.money.payments.providers import fake_provider
from apps.money.payments.providers.stripe import StripeProvider
from apps.money.payments.tests.stripe_fakes import WEBHOOK_SECRET, RecordingHTTPClient
from apps.users.accounts.models import User
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db

PAYOUTS = "/api/v1/sell/payouts/"


@pytest.fixture
def her(client: Client) -> User:
    user = make_user("ada@example.com")
    client.force_login(user)
    return user


def link(client: Client, return_to: str = "/sell/bags/abc/payouts") -> Any:
    return client.post(
        f"{PAYOUTS}account-link/", {"return_to": return_to}, content_type="application/json"
    )


def test_nothing_set_up_at_first(client: Client, her: User) -> None:
    body = client.get(PAYOUTS).json()
    assert body == {
        "payout_account": {
            "state": "not_set_up",
            "started": False,
            "bank_name": "",
            "bank_last4": "",
            "currency": "",
        },
        "card": {"state": "not_set_up", "brand": "", "last4": ""},
        "ready_to_list": False,
        "required_to_list": False,
    }


def test_signed_out_is_refused(client: Client) -> None:
    assert client.get(PAYOUTS).status_code in (401, 403)


def test_the_payout_account_from_link_to_set_up(client: Client, her: User, settings: Any) -> None:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    stripe = fake_provider()

    response = link(client, "/sell/bags/abc/payouts?from=list")

    assert response.status_code == 200, response.content
    assert response.json()["url"].startswith("https://connect.stripe.test/setup/")
    setup = PayoutSetup.objects.get(user=her)
    assert stripe.account_emails[setup.stripe_account_id] == "ada@example.com"
    sent = stripe.links[-1]
    assert (
        sent["return_url"]
        == "https://samwabluxury.com/sell/bags/abc/payouts?from=list&payouts=back"
    )
    assert sent["refresh_url"].endswith("?from=list&payouts=again")
    started = client.get(PAYOUTS).json()["payout_account"]
    assert (started["state"], started["started"]) == ("not_set_up", True)

    # A second link reuses her account: one account each.
    link(client)
    assert len(stripe.accounts) == 1

    stripe.finish_payout_account(setup.stripe_account_id, payouts_enabled=False)
    assert client.get(PAYOUTS).json()["payout_account"]["state"] == "checking"

    stripe.finish_payout_account(setup.stripe_account_id)
    account = client.get(PAYOUTS).json()["payout_account"]
    assert account == {
        "state": "set_up",
        "started": True,
        "bank_name": "STRIPE TEST BANK",
        "bank_last4": "0912",
        "currency": "USD",
    }


def test_stripe_asking_for_more_is_action_needed(client: Client, her: User) -> None:
    link(client)
    setup = PayoutSetup.objects.get(user=her)
    stripe = fake_provider()
    stripe.finish_payout_account(setup.stripe_account_id, payouts_enabled=False)
    from dataclasses import replace

    stripe.accounts[setup.stripe_account_id] = replace(
        stripe.accounts[setup.stripe_account_id],
        currently_due=("individual.verification.document",),
    )
    assert client.get(PAYOUTS).json()["payout_account"]["state"] == "action_needed"


@pytest.mark.parametrize(
    "return_to", ["https://evil.example/x", "//evil.example/x", "sell/bags", "/\\evil.example"]
)
def test_only_a_path_on_our_site_to_come_back_to(client: Client, her: User, return_to: str) -> None:
    response = link(client, return_to)
    assert response.status_code == 422 or response.status_code == 400
    assert not PayoutSetup.objects.filter(user=her).exclude(stripe_account_id="").exists()


def test_the_card_on_file(client: Client, her: User) -> None:
    stripe = fake_provider()

    started = client.post(f"{PAYOUTS}card/")

    assert started.status_code == 200, started.content
    secret = started.json()["client_secret"]
    setup = PayoutSetup.objects.get(user=her)
    assert secret.startswith(setup.card_setup_id)
    assert stripe.customers[setup.stripe_customer_id] == "ada@example.com"

    # Not confirmed yet: nothing saved.
    done = client.post(
        f"{PAYOUTS}card/done/",
        {"setup_intent_id": setup.card_setup_id},
        content_type="application/json",
    )
    assert done.json()["card"] == {"state": "not_set_up", "brand": "", "last4": ""}

    stripe.finish_card_setup(setup.card_setup_id)
    done = client.post(
        f"{PAYOUTS}card/done/",
        {"setup_intent_id": setup.card_setup_id},
        content_type="application/json",
    )
    assert done.json()["card"] == {"state": "saved", "brand": "Visa", "last4": "4417"}
    setup.refresh_from_db()
    assert setup.card_payment_method_id.startswith("pm_fake_")

    # A second card keeps the same customer.
    client.post(f"{PAYOUTS}card/")
    assert len(stripe.customers) == 1


def test_another_card_setup_is_not_hers(client: Client, her: User) -> None:
    client.post(f"{PAYOUTS}card/")
    response = client.post(
        f"{PAYOUTS}card/done/",
        {"setup_intent_id": "seti_someone_else"},
        content_type="application/json",
    )
    assert response.status_code == 404


def test_both_done_is_ready_to_list(client: Client, her: User) -> None:
    stripe = fake_provider()
    link(client)
    client.post(f"{PAYOUTS}card/")
    setup = PayoutSetup.objects.get(user=her)
    stripe.finish_payout_account(setup.stripe_account_id)
    stripe.finish_card_setup(setup.card_setup_id)
    assert client.get(PAYOUTS).json()["ready_to_list"] is True


def test_stripe_down_keeps_what_we_knew(client: Client, her: User) -> None:
    stripe = fake_provider()
    link(client)
    stripe.fail_next = True
    response = client.get(PAYOUTS)
    assert response.status_code == 200
    assert response.json()["payout_account"]["state"] == "not_set_up"


def test_stripe_down_when_starting_is_a_502(client: Client, her: User) -> None:
    fake_provider().fail_next = True
    response = link(client)
    assert response.status_code == 502
    assert response.json()["code"] == "payment_provider_error"


def test_the_webhook_saves_the_card(client: Client, her: User) -> None:
    stripe = fake_provider()
    client.post(f"{PAYOUTS}card/")
    setup = PayoutSetup.objects.get(user=her)
    stripe.finish_card_setup(setup.card_setup_id, brand="Mastercard", last4="5454")
    event = {
        "id": "evt_seti_1",
        "type": "setup_intent.succeeded",
        "livemode": False,
        "data": {"object": {"id": setup.card_setup_id, "object": "setup_intent"}},
    }
    response = client.post("/webhooks/stripe/", json.dumps(event), content_type="application/json")
    assert response.status_code == 200
    setup.refresh_from_db()
    assert (setup.card_brand, setup.card_last4) == ("Mastercard", "5454")


def test_the_webhook_updates_the_account(client: Client, her: User) -> None:
    stripe = fake_provider()
    link(client)
    setup = PayoutSetup.objects.get(user=her)
    stripe.finish_payout_account(setup.stripe_account_id)
    event = {
        "id": "evt_acct_1",
        "type": "account.updated",
        "livemode": False,
        "data": {"object": {"id": setup.stripe_account_id, "object": "account"}},
    }
    client.post("/webhooks/stripe/", json.dumps(event), content_type="application/json")
    setup.refresh_from_db()
    assert setup.payouts_enabled and setup.bank_last4 == "0912"


# ---------- what Stripe is sent and how its answers are read ----------


def stripe_with(http: RecordingHTTPClient) -> StripeProvider:
    return StripeProvider(
        secret_key="sk_test_only",  # noqa: S106 (made up)
        webhook_secret=WEBHOOK_SECRET,
        http_client=http,
    )


def test_stripe_gets_a_us_express_account_samwab_is_responsible_for() -> None:
    http = RecordingHTTPClient({"id": "acct_1", "object": "account", "details_submitted": False})

    account = stripe_with(http).create_payout_account(
        email="ada@example.com", reference="user:1", idempotency_key="payout-account-1"
    )

    call = http.calls[0]
    assert call["url"].endswith("/v1/accounts")
    assert call["headers"]["Idempotency-Key"] == "payout-account-1"
    sent = call["data"]
    assert sent["country"] == ["US"] and sent["default_currency"] == ["usd"]
    assert sent["controller[stripe_dashboard][type]"] == ["express"]
    assert sent["controller[fees][payer]"] == ["application"]
    assert sent["capabilities[transfers][requested]"] == ["true"]
    assert (account.id, account.details_submitted, account.payouts_enabled) == (
        "acct_1",
        False,
        False,
    )


def test_stripe_account_answer_shows_only_the_bank_name_and_last_four() -> None:
    http = RecordingHTTPClient(
        {
            "id": "acct_1",
            "object": "account",
            "details_submitted": True,
            "payouts_enabled": True,
            "default_currency": "usd",
            "requirements": {"currently_due": [], "disabled_reason": None},
            "external_accounts": {
                "object": "list",
                "data": [
                    {
                        "id": "ba_1",
                        "object": "bank_account",
                        "bank_name": "STRIPE TEST BANK",
                        "last4": "6789",
                        "currency": "usd",
                        "default_for_currency": True,
                        "routing_number": "110000000",
                    }
                ],
            },
        }
    )
    account = stripe_with(http).get_payout_account("acct_1")
    assert (account.bank_name, account.bank_last4, account.currency) == (
        "STRIPE TEST BANK",
        "6789",
        "USD",
    )
    assert "110000000" not in repr(account)


def test_stripe_link_comes_back_to_our_pages() -> None:
    http = RecordingHTTPClient({"object": "account_link", "url": "https://connect.stripe.com/x"})
    url = stripe_with(http).payout_account_link(
        "acct_1",
        return_url="https://samwabluxury.com/a?payouts=back",
        refresh_url="https://samwabluxury.com/a?payouts=again",
    )
    assert url == "https://connect.stripe.com/x"
    sent = http.calls[0]["data"]
    assert sent["type"] == ["account_onboarding"]
    assert sent["return_url"] == ["https://samwabluxury.com/a?payouts=back"]


def test_stripe_card_setup_is_cards_only_for_later() -> None:
    http = RecordingHTTPClient(
        {
            "id": "seti_1",
            "object": "setup_intent",
            "status": "requires_payment_method",
            "client_secret": "seti_1_secret_x",
        }
    )
    setup = stripe_with(http).start_card_setup("cus_1", reference="user:1", idempotency_key="k")
    sent = http.calls[0]["data"]
    assert sent["usage"] == ["off_session"] and sent["payment_method_types[0]"] == ["card"]
    assert setup.client_secret == "seti_1_secret_x"  # noqa: S105 (made up)
    assert "secret" not in repr(setup)


def test_stripe_saved_card_reads_as_network_and_last_four() -> None:
    http = RecordingHTTPClient(
        {
            "id": "seti_1",
            "object": "setup_intent",
            "status": "succeeded",
            "client_secret": "seti_1_secret_x",
            "payment_method": {
                "id": "pm_1",
                "object": "payment_method",
                "card": {"brand": "visa", "last4": "4242"},
            },
        }
    )
    setup = stripe_with(http).get_card_setup("seti_1")
    assert (setup.payment_method, setup.card_brand, setup.card_last4) == ("pm_1", "Visa", "4242")
    assert "expand[0]=payment_method" in http.calls[0]["url"].replace("%5B", "[").replace(
        "%5D", "]"
    )


def test_a_stripe_failure_is_our_one_error() -> None:
    http = RecordingHTTPClient(
        {"error": {"type": "invalid_request_error", "code": "x"}}, status=400
    )
    with pytest.raises(PaymentProviderError):
        stripe_with(http).get_payout_account("acct_1")
