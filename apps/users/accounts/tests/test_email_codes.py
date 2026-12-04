"""Verifying her email with a 6-digit code, now or later (build E26).

The Figma sign-up has "Verify later" and My Vault's "Verify your email" card.
allauth only sends codes when verifying is required before sign-in (its start-up
check refuses codes with optional verification), so these codes are ours: allauth
signs her up and in (verification "optional"), and our adapter emails our code
instead of allauth's link. The code is stored hashed, works for 15 minutes and 3
tries, and a new code stops the old one ("the old code stops working").
"""

from datetime import timedelta
from typing import Any

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.test import Client
from django.utils import timezone

from apps.users.accounts import email_codes
from apps.users.accounts.models import EmailCode, User
from apps.users.accounts.tests.helpers import last_code, set_password, sign_up

pytestmark = pytest.mark.django_db

SEND = "/api/v1/me/email/send-code/"
VERIFY = "/api/v1/me/email/verify/"
ME = "/api/v1/me/"


def check(client: Client, code: str) -> Any:
    return client.post(VERIFY, {"code": code}, content_type="application/json")


def wrong(code: str) -> str:
    return "000000" if code != "000000" else "111111"


def verified(user_email: str = "ada@example.com") -> bool:
    return bool(EmailAddress.objects.filter(email=user_email, verified=True).exists())


def age_codes(seconds: int) -> None:
    EmailCode.objects.update(created_at=timezone.now() - timedelta(seconds=seconds))


@pytest.fixture
def ada(client: Client) -> Client:
    """Signed up with her email only (step 1): signed in, the first code emailed."""
    sign_up(client)
    return client


# ---------- the first code, sent at sign-up ----------


def test_sign_up_emails_a_six_digit_code_not_a_link(ada: Client) -> None:
    [email] = mail.outbox
    assert email.to == ["ada@example.com"]
    assert email.subject == "Your Samwab sign-up code"  # our own subject since E32a
    assert len(last_code()) == 6
    assert "http" not in email.body


def test_the_code_is_stored_hashed(ada: Client) -> None:
    stored = EmailCode.objects.get()

    assert last_code() not in stored.code_hash
    assert len(stored.code_hash) == 64


def test_me_says_whether_her_email_is_verified(ada: Client) -> None:
    assert ada.get(ME).json()["email_verified"] is False

    check(ada, last_code())

    assert ada.get(ME).json()["email_verified"] is True


# ---------- entering it ----------


def test_the_right_code_verifies_her_email(ada: Client) -> None:
    response = check(ada, last_code())

    assert response.status_code == 200
    assert response.json()["email_verified"] is True
    assert verified()


def test_a_wrong_code_is_refused_in_the_screens_words(ada: Client) -> None:
    response = check(ada, wrong(last_code()))

    assert response.status_code == 422
    assert response.json()["code"] == "incorrect_code"
    assert response.json()["detail"] == (
        "That code doesn’t match. Check the newest email, or send a new code."
    )
    assert not verified()


@pytest.mark.parametrize("typed", ["", "12345", "1234567", "12a456", None])
def test_something_that_is_not_six_digits_is_refused(ada: Client, typed: Any) -> None:
    response = ada.post(VERIFY, {"code": typed}, content_type="application/json")

    assert response.status_code == 400
    assert not verified()


def test_three_wrong_tries_end_the_code(ada: Client) -> None:
    right = last_code()
    for _ in range(3):
        check(ada, wrong(right))

    response = check(ada, right)

    assert response.status_code == 422
    assert response.json()["code"] == "code_expired"
    assert response.json()["detail"] == (
        "That code has expired or was already used. Send a new code."
    )
    assert not verified()


def test_a_code_works_for_15_minutes(ada: Client) -> None:
    code = last_code()
    EmailCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))

    response = check(ada, code)

    assert response.json()["code"] == "code_expired"
    assert not verified()


def test_a_code_works_once(ada: Client) -> None:
    code = last_code()
    check(ada, code)

    response = check(ada, code)

    assert response.status_code == 200  # already verified: nothing to do


def test_without_a_code_waiting_she_is_told_to_send_one(ada: Client) -> None:
    EmailCode.objects.all().delete()

    response = check(ada, "123456")

    assert response.json()["code"] == "code_expired"


def test_her_code_does_not_verify_someone_else(ada: Client) -> None:
    code = last_code()
    other = Client()
    sign_up(other, email="bola@example.com")

    response = check(other, code)

    assert response.status_code == 422
    assert not verified()
    assert not verified("bola@example.com")


def test_verifying_needs_her_to_be_signed_in(client: Client) -> None:
    assert client.post(VERIFY, {"code": "123456"}, content_type="application/json").status_code in (
        401,
        403,
    )


# ---------- a new code ----------


def test_a_new_code_stops_the_old_one(ada: Client) -> None:
    old = last_code()
    age_codes(61)

    sent = ada.post(SEND)
    new = last_code()

    assert sent.status_code == 202
    assert sent.json() == {"sent_to": "ada@example.com", "resend_after_seconds": 60}
    assert EmailCode.objects.filter(used_at__isnull=True).count() == 1
    if old != new:  # the old code no longer matches: only the newest one does
        assert check(ada, old).json()["code"] == "incorrect_code"
    assert check(ada, new).status_code == 200


def test_a_new_code_waits_a_minute(ada: Client) -> None:
    response = ada.post(SEND)

    assert response.status_code == 429
    assert response.json()["code"] == "code_too_soon"
    assert response.json()["detail"].startswith("Wait ")
    assert response.json()["detail"].endswith(" seconds, then send a new code.")
    assert len(mail.outbox) == 1


def test_no_more_than_five_codes_an_hour(ada: Client) -> None:
    for _ in range(4):
        age_codes(61)
        assert ada.post(SEND).status_code == 202
    age_codes(61)

    response = ada.post(SEND)

    assert response.status_code == 429
    assert response.json()["detail"] == (
        "That’s a lot of codes. Wait an hour, then send a new one."
    )


def test_codes_older_than_an_hour_do_not_count(ada: Client) -> None:
    for _ in range(4):
        age_codes(61)
        ada.post(SEND)
    EmailCode.objects.update(created_at=timezone.now() - timedelta(hours=2))

    assert ada.post(SEND).status_code == 202


def test_no_code_once_verified(ada: Client) -> None:
    check(ada, last_code())
    age_codes(61)

    response = ada.post(SEND)

    assert response.status_code == 409
    assert response.json()["code"] == "email_already_verified"
    assert response.json()["detail"] == "Your email is already verified."


def test_verify_later_from_my_vault_after_signing_in_again(ada: Client) -> None:
    set_password(ada)
    ada.logout()
    other = Client()
    other.post(
        "/_allauth/browser/v1/auth/login",
        {"email": "ada@example.com", "password": "correct-horse-battery-9"},
        content_type="application/json",
    )
    age_codes(61)

    other.post(SEND)

    assert check(other, last_code()).status_code == 200
    assert verified()


def test_the_code_email_uses_the_house_wording(ada: Client) -> None:
    assert "SAMWAB Luxury, LLC" in mail.outbox[0].body  # the legal name since E32a


def test_an_account_without_an_email_row_gets_one_when_it_verifies() -> None:
    """An account made in the admin has no allauth email row; verifying makes it."""
    from django.test import RequestFactory

    user = User.objects.create_user("olu@example.com", "correct-horse-battery-9")
    code = email_codes.send(user, RequestFactory().get("/"))

    email_codes.verify(user, code)

    assert verified("olu@example.com")


def test_when_allauth_asks_again_too_soon_nothing_is_sent(ada: Client) -> None:
    """allauth's hook goes through our limits too, quietly (no error mid-request)."""
    from types import SimpleNamespace

    from django.test import RequestFactory

    from apps.users.accounts.adapter import AccountAdapter

    user = User.objects.get()
    confirmation = SimpleNamespace(email_address=SimpleNamespace(user=user))

    AccountAdapter().send_confirmation_mail(RequestFactory().get("/"), confirmation, False)

    assert len(mail.outbox) == 1  # only the sign-up code


def test_a_code_row_names_its_email(ada: Client) -> None:
    assert str(EmailCode.objects.get()) == "Email code for ada@example.com"
