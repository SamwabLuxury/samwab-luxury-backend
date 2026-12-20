"""S1.3 "Confirm it's you" with Stripe Identity (build E59)."""

import json
from typing import Any

import pytest
from django.test import Client

from apps.money.payments.models import IdentityCheck
from apps.money.payments.providers import fake_provider
from apps.money.payments.providers.stripe import StripeProvider
from apps.money.payments.tests.stripe_fakes import WEBHOOK_SECRET, RecordingHTTPClient
from apps.users.accounts.models import User
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db

IDENTITY = "/api/v1/sell/identity/"


@pytest.fixture
def her(client: Client) -> User:
    user = make_user("ada@example.com")
    client.force_login(user)
    return user


def start(client: Client, return_to: str = "/become-seller?step=identity") -> Any:
    return client.post(
        f"{IDENTITY}start/", {"return_to": return_to}, content_type="application/json"
    )


def session(user: User) -> str:
    return IdentityCheck.objects.get(user=user).stripe_session_id


def test_not_started_at_first(client: Client, her: User) -> None:
    assert client.get(IDENTITY).json() == {
        "state": "not_started",
        "problem": "",
        "required_to_list": False,
    }


def test_signed_out_is_refused(client: Client) -> None:
    assert client.get(IDENTITY).status_code in (401, 403)


def test_from_stripes_page_to_verified(client: Client, her: User, settings: Any) -> None:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    stripe = fake_provider()

    response = start(client)

    assert response.status_code == 200, response.content
    assert response.json()["url"].startswith("https://verify.stripe.test/start/")
    assert (
        stripe.identity_returns[session(her)]
        == "https://samwabluxury.com/become-seller?step=identity&identity=back"
    )
    # Opened, not finished on Stripe's page: still not started for her.
    assert client.get(IDENTITY).json()["state"] == "not_started"

    stripe.finish_identity_check(session(her), "processing")
    assert client.get(IDENTITY).json()["state"] == "processing"

    stripe.finish_identity_check(session(her), "verified")
    assert client.get(IDENTITY).json()["state"] == "verified"
    check = IdentityCheck.objects.get(user=her)
    assert check.verified_at is not None


def test_refused_says_what_to_do_and_a_new_try_starts_afresh(client: Client, her: User) -> None:
    stripe = fake_provider()
    start(client)
    first = session(her)
    stripe.finish_identity_check(first, "requires_input", "selfie_face_mismatch")

    body = client.get(IDENTITY).json()
    assert body["state"] == "try_again"
    assert body["problem"].startswith("Your selfie didn't match the photo on your ID.")

    start(client)
    assert session(her) != first
    assert client.get(IDENTITY).json() == {
        "state": "not_started",
        "problem": "",
        "required_to_list": False,
    }
    assert IdentityCheck.objects.filter(user=her).count() == 1


def test_an_unknown_reason_reads_plainly(client: Client, her: User) -> None:
    start(client)
    fake_provider().finish_identity_check(session(her), "requires_input", "something_new")
    assert client.get(IDENTITY).json()["problem"] == (
        "Stripe couldn't confirm it's you. Please try again."
    )


def test_nothing_to_start_once_verified(client: Client, her: User) -> None:
    start(client)
    fake_provider().finish_identity_check(session(her), "verified")
    client.get(IDENTITY)
    response = start(client)
    assert response.status_code == 409
    assert response.json()["code"] == "identity_already_verified"


@pytest.mark.parametrize("return_to", ["https://evil.example/x", "//evil.example", "home"])
def test_only_a_path_on_our_site(client: Client, her: User, return_to: str) -> None:
    assert start(client, return_to).status_code in (400, 422)
    assert not IdentityCheck.objects.filter(user=her).exists()


def test_stripe_down_keeps_what_we_knew(client: Client, her: User) -> None:
    start(client)
    fake_provider().fail_next = True
    response = client.get(IDENTITY)
    assert response.status_code == 200
    assert response.json()["state"] == "not_started"


def test_the_webhook_records_the_outcome(client: Client, her: User) -> None:
    start(client)
    fake_provider().finish_identity_check(session(her), "verified")
    event = {
        "id": "evt_vs_1",
        "type": "identity.verification_session.verified",
        "livemode": False,
        "data": {"object": {"id": session(her), "object": "identity.verification_session"}},
    }
    response = client.post("/webhooks/stripe/", json.dumps(event), content_type="application/json")
    assert response.status_code == 200
    assert IdentityCheck.objects.get(user=her).status == "verified"


def stripe_with(http: RecordingHTTPClient) -> StripeProvider:
    return StripeProvider(
        secret_key="sk_test_only",  # noqa: S106 (made up)
        webhook_secret=WEBHOOK_SECRET,
        http_client=http,
    )


def test_stripe_is_asked_for_a_document_and_a_matching_live_selfie() -> None:
    http = RecordingHTTPClient(
        {
            "id": "vs_1",
            "object": "identity.verification_session",
            "status": "requires_input",
            "url": "https://verify.stripe.com/start/x",
        }
    )
    check = stripe_with(http).start_identity_check(
        email="ada@example.com",
        reference="user:1",
        return_url="https://samwabluxury.com/become-seller?identity=back",
        idempotency_key="identity-1",
    )
    call = http.calls[0]
    assert call["url"].endswith("/v1/identity/verification_sessions")
    sent = call["data"]
    assert sent["type"] == ["document"]
    assert sent["options[document][require_matching_selfie]"] == ["true"]
    assert sent["options[document][require_live_capture]"] == ["true"]
    assert sent["provided_details[email]"] == ["ada@example.com"]
    assert (check.id, check.status, check.url) == (
        "vs_1",
        "requires_input",
        "https://verify.stripe.com/start/x",
    )


def test_stripe_refusal_reads_as_its_code_only() -> None:
    http = RecordingHTTPClient(
        {
            "id": "vs_1",
            "object": "identity.verification_session",
            "status": "requires_input",
            "last_error": {"code": "document_expired", "reason": "The document is expired."},
        }
    )
    check = stripe_with(http).get_identity_check("vs_1")
    assert (check.status, check.error_code) == ("requires_input", "document_expired")
