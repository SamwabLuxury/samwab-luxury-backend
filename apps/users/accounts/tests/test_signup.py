"""Sign-up, email codes, login, logout and password reset, through allauth's API.

These run the real HTTP flow the web app uses, at /_allauth/browser/v1/.
allauth answers in its own format: {"status", "data", "meta"} or {"status", "errors"}.

Build E26 follows the Figma screens (05 Sign up, 05 Forgot password, 05 Sign in;
read 1 Dec): 1 the email only, and she is signed in; 2 the 6-digit code, or
"Verify later"; 3 create a password. Every message is the screens' own wording.
The lead chose (1 Dec) to say plainly when an email has no account or already has
one, as the screens do; the reset screen still never says.
"""

import pytest
from django.core import mail
from django.test import Client

from apps.users.accounts.models import User
from apps.users.accounts.tests.helpers import (
    PASSWORD,
    error_codes,
    last_code,
    pending_flows,
    post,
    set_password,
    sign_up,
    sign_up_and_verify,
    verify,
)

pytestmark = pytest.mark.django_db

ME_URL = "/api/v1/me/"
EMAILS = "/_allauth/browser/v1/account/email"


def messages(response: object) -> list[str]:
    return [error["message"] for error in response.json()["errors"]]  # type: ignore[attr-defined]


def is_verified(client: Client) -> bool:
    return any(email["verified"] for email in client.get(EMAILS).json()["data"])


# ---------- step 1: the email ----------


def test_sign_up_with_the_email_only_signs_her_in_and_sends_the_code(client: Client) -> None:
    response = sign_up(client)

    assert response.status_code == 200
    assert response.json()["meta"]["is_authenticated"] is True
    assert response.json()["data"]["user"]["has_usable_password"] is False
    assert User.objects.count() == 1
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["ada@example.com"]
    assert mail.outbox[0].subject == "Your Samwab sign-up code"  # E32a
    assert "SAMWAB Luxury, LLC" in mail.outbox[0].body
    assert client.get(ME_URL).status_code == 200


def test_the_code_is_six_digits(client: Client) -> None:
    sign_up(client)

    code = last_code()

    assert len(code) == 6
    assert code.isdigit()


def test_the_password_reset_code_is_six_digits(client: Client) -> None:
    sign_up_and_verify(client)
    client.logout()
    mail.outbox.clear()

    post(client, "/password/request", {"email": "ada@example.com"})
    code = last_code()

    assert len(code) == 6
    assert code.isdigit()


def test_codes_use_allauths_documented_setting() -> None:
    """One documented setting shapes every code, so a renamed allauth setting cannot break it."""
    from allauth.account import app_settings

    six_digits = {"numeric": True, "length": 6, "dashed": False}

    assert six_digits == app_settings.EMAIL_VERIFICATION_BY_CODE_FORMAT
    assert six_digits == app_settings.PASSWORD_RESET_BY_CODE_FORMAT


@pytest.mark.parametrize("intent", ["buyer", "owner", "dealer"])
def test_the_sign_up_page_used_is_recorded(client: Client, intent: str) -> None:
    sign_up(client, intent=intent)

    assert User.objects.get().signup_intent == intent


@pytest.mark.parametrize("missing", [{}, {"intent": ""}, {"intent": None}])
def test_intent_defaults_to_buyer(client: Client, missing: dict[str, object]) -> None:
    post(client, "/signup", {"email": "ada@example.com", **missing})

    assert User.objects.get().signup_intent == "buyer"


@pytest.mark.parametrize("bad_intent", ["admin", "owner ", "OWNER", "seller", 3])
def test_an_unknown_intent_is_refused_and_creates_nothing(
    client: Client, bad_intent: object
) -> None:
    response = sign_up(client, intent=bad_intent)

    assert response.status_code == 400
    assert error_codes(response) == [("intent", "invalid_choice")]
    assert User.objects.count() == 0
    assert mail.outbox == []


def test_sign_up_never_grants_a_role(client: Client) -> None:
    sign_up_and_verify(client, intent="dealer")

    user = User.objects.get()
    assert list(user.groups.all()) == []
    assert user.is_staff is False


def test_email_is_stored_in_lowercase(client: Client) -> None:
    sign_up(client, email="  Ada.Obi@Example.COM ")

    assert User.objects.get().email == "ada.obi@example.com"


@pytest.mark.parametrize("bad_email", ["", "not-an-email", "ada@", "@example.com"])
def test_a_bad_email_is_refused(client: Client, bad_email: str) -> None:
    response = sign_up(client, email=bad_email)

    assert response.status_code == 400
    assert "email" in {param for param, _ in error_codes(response)}
    assert User.objects.count() == 0


def test_an_email_that_already_has_an_account_says_so(client: Client) -> None:
    """Figma "Sign up · state · email already has an account" (the lead's choice, 1 Dec)."""
    sign_up(client, email="ada@example.com")
    mail.outbox.clear()

    response = sign_up(Client(), email="ADA@Example.com")

    assert response.status_code == 400
    assert error_codes(response) == [("email", "email_taken")]
    assert messages(response) == [
        "There’s already a Samwab account with this email. Sign in with your password instead."
    ]
    assert User.objects.count() == 1


def test_signing_up_while_logged_in_is_refused(client: Client) -> None:
    sign_up_and_verify(client)

    response = sign_up(client, email="second@example.com")

    assert response.status_code == 409
    assert User.objects.count() == 1


# ---------- step 2: the code, now or later (more in test_email_codes.py) ----------


def test_the_right_code_verifies_the_email(client: Client) -> None:
    sign_up(client)

    response = verify(client, last_code())

    assert response.status_code == 200
    assert response.json()["email"] == "ada@example.com"
    assert response.json()["email_verified"] is True
    assert is_verified(client)


def test_verify_later_keeps_her_signed_in_unverified(client: Client) -> None:
    sign_up(client)
    set_password(client)

    assert client.get(ME_URL).status_code == 200
    assert client.get(ME_URL).json()["email_verified"] is False
    assert not is_verified(client)


def test_a_code_needs_her_to_be_signed_in(client: Client) -> None:
    response = verify(client, "123456")

    assert response.status_code in (401, 403)


# ---------- step 3: the password ----------


def test_creating_the_password(client: Client) -> None:
    sign_up(client)

    response = set_password(client)

    assert response.status_code == 200
    assert response.json()["data"]["user"]["has_usable_password"] is True
    assert User.objects.get().check_password(PASSWORD)


@pytest.mark.parametrize(
    ("password", "code", "words"),
    [
        ("short1a", "password_too_short", "Use at least 8 characters."),
        ("abcdefghjk", "password_needs_letter_and_number", "Use a letter and a number."),
        ("83920174", "password_needs_letter_and_number", "Use a letter and a number."),
        ("password1", "password_too_common", "That password is too easy to guess. Try another."),
        (
            "ada@example.com1",
            "password_too_similar",
            "Choose a password that isn’t like your email.",
        ),
    ],
)
def test_the_password_rules_are_the_screens_rules(
    client: Client, password: str, code: str, words: str
) -> None:
    sign_up(client)

    response = set_password(client, password)

    assert response.status_code == 400
    assert ("new_password", code) in error_codes(response)
    assert words in messages(response)
    assert User.objects.get().has_usable_password() is False


def test_a_password_once_set_needs_the_current_one_to_change(client: Client) -> None:
    sign_up_and_verify(client)

    response = set_password(client, "another-pass-2026")

    assert response.status_code == 400
    assert User.objects.get().check_password(PASSWORD)


# ---------- signing in ----------


def test_login_with_the_right_password(client: Client) -> None:
    sign_up_and_verify(client)
    client.logout()

    response = post(client, "/login", {"email": "ADA@example.com", "password": PASSWORD})

    assert response.status_code == 200
    assert response.json()["meta"]["is_authenticated"] is True


def test_login_with_a_wrong_password(client: Client) -> None:
    sign_up_and_verify(client)
    client.logout()

    response = post(client, "/login", {"email": "ada@example.com", "password": PASSWORD + "x"})

    assert response.status_code == 400
    assert error_codes(response) == [("password", "email_password_mismatch")]
    assert messages(response) == [
        "That email and password don’t match. Try again, or reset your password."
    ]


def test_login_with_an_email_that_has_no_account_says_so(client: Client) -> None:
    """Figma "Sign in · no account for this email" (the lead's choice, 1 Dec)."""
    response = post(client, "/login", {"email": "Amara.Bell@example.com", "password": PASSWORD})

    assert response.status_code == 400
    assert error_codes(response) == [("email", "no_account")]
    assert messages(response) == [
        "There’s no Samwab account for amara.bell@example.com. "
        "Check the spelling, or create an account with this email."
    ]


def test_unknown_emails_count_towards_the_login_limit(client: Client) -> None:
    """Guessing emails is slowed down like guessing passwords (10 tries a minute)."""
    codes = [
        error_codes(post(client, "/login", {"email": f"g{n}@example.com", "password": "x"}))
        for n in range(11)
    ]

    assert codes[0] == [("email", "no_account")]
    assert codes[10] == [(None, "too_many_login_attempts")]


def test_login_before_verifying_works(client: Client) -> None:
    sign_up(client)
    set_password(client)
    client.logout()
    other = Client()

    response = post(other, "/login", {"email": "ada@example.com", "password": PASSWORD})

    assert response.status_code == 200
    assert other.get(ME_URL).status_code == 200


def test_a_blocked_account_cannot_log_in(client: Client) -> None:
    sign_up_and_verify(client)
    client.logout()
    User.objects.update(is_active=False)

    response = post(client, "/login", {"email": "ada@example.com", "password": PASSWORD})

    assert response.json()["meta"]["is_authenticated"] is False
    assert client.get(ME_URL).status_code == 401


def test_logout_ends_the_session(client: Client) -> None:
    sign_up_and_verify(client)

    response = client.delete("/_allauth/browser/v1/auth/session")

    assert response.status_code == 401
    assert response.json()["meta"]["is_authenticated"] is False
    assert client.get(ME_URL).status_code == 401


def test_repeated_wrong_passwords_are_slowed_down(client: Client) -> None:
    """After 5 wrong passwords for one email, login is refused for 5 minutes."""
    sign_up_and_verify(client)
    client.logout()
    codes = [
        error_codes(post(client, "/login", {"email": "ada@example.com", "password": f"w-{n}"}))
        for n in range(6)
    ]

    assert codes[:5] == [[("password", "email_password_mismatch")]] * 5
    assert codes[5] == [(None, "too_many_login_attempts")]


def test_the_right_password_is_refused_while_slowed_down(client: Client) -> None:
    sign_up_and_verify(client)
    client.logout()
    for n in range(5):
        post(client, "/login", {"email": "ada@example.com", "password": f"w-{n}"})

    response = post(client, "/login", {"email": "ada@example.com", "password": PASSWORD})

    assert response.status_code == 400
    assert error_codes(response) == [(None, "too_many_login_attempts")]
    assert messages(response) == ["Too many tries. Wait a few minutes, then try again."]
    assert client.get(ME_URL).status_code == 401


# ---------- forgot password ----------


def test_password_reset_signs_her_in_and_signs_out_other_devices(client: Client) -> None:
    sign_up_and_verify(client)
    elsewhere = Client()
    post(elsewhere, "/login", {"email": "ada@example.com", "password": PASSWORD})
    client.logout()
    mail.outbox.clear()

    request = post(client, "/password/request", {"email": "Ada@Example.com"})
    code = last_code()
    reset = post(client, "/password/reset", {"key": code, "password": "brand-new-pass-7731"})

    assert request.status_code == 401
    assert pending_flows(request) == ["password_reset_by_code"]
    assert reset.status_code == 200
    assert reset.json()["meta"]["is_authenticated"] is True
    assert client.get(ME_URL).status_code == 200
    assert elsewhere.get(ME_URL).status_code == 401
    user = User.objects.get()
    assert user.check_password("brand-new-pass-7731") is True


def test_the_reset_code_works_for_10_minutes() -> None:
    from allauth.account import app_settings

    assert app_settings.PASSWORD_RESET_BY_CODE_TIMEOUT == 600


def test_an_expired_reset_code_says_so(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    sign_up_and_verify(client)
    client.logout()
    mail.outbox.clear()
    post(client, "/password/request", {"email": "ada@example.com"})
    code = last_code()
    later = time.time() + 601
    monkeypatch.setattr(time, "time", lambda: later)

    response = post(client, "/password/reset", {"key": code, "password": "brand-new-pass-7731"})

    assert response.status_code == 409
    assert messages(response) == [
        "That code has expired. Send a new one; the old code stops working."
    ]
    assert User.objects.get().check_password(PASSWORD) is True


def test_password_reset_with_a_wrong_code_changes_nothing(client: Client) -> None:
    sign_up_and_verify(client)
    client.logout()
    mail.outbox.clear()
    post(client, "/password/request", {"email": "ada@example.com"})
    wrong = "000000" if last_code() != "000000" else "111111"

    response = post(client, "/password/reset", {"key": wrong, "password": "brand-new-pass-7731"})

    assert response.status_code == 400
    assert messages(response) == [
        "That code doesn’t match. Check the newest email, or send a new code."
    ]
    assert User.objects.get().check_password(PASSWORD) is True


def test_password_reset_for_an_unknown_email_reveals_nothing(client: Client) -> None:
    """Figma: "If there's an account for …, we've sent a 6-digit code"."""
    response = post(client, "/password/request", {"email": "nobody@example.com"})

    assert response.status_code == 401
    assert pending_flows(response) == ["password_reset_by_code"]
    assert User.objects.count() == 0


def test_the_new_password_follows_the_same_rules(client: Client) -> None:
    sign_up_and_verify(client)
    client.logout()
    mail.outbox.clear()
    post(client, "/password/request", {"email": "ada@example.com"})

    response = post(client, "/password/reset", {"key": last_code(), "password": "abcdefghjk"})

    assert response.status_code == 400
    assert "Use a letter and a number." in messages(response)


# ---------- the web app's set-up calls ----------


def test_the_config_call_hands_out_the_csrf_cookie(client: Client) -> None:
    response = client.get("/_allauth/browser/v1/config")

    assert response.status_code == 200
    assert "csrftoken" in response.cookies


def test_sign_up_needs_the_csrf_token() -> None:
    client = Client(enforce_csrf_checks=True)

    without = sign_up(client)
    token = client.get("/_allauth/browser/v1/config").cookies["csrftoken"].value
    with_token = client.post(
        "/_allauth/browser/v1/auth/signup",
        data={"email": "ada@example.com"},
        content_type="application/json",
        headers={"X-CSRFToken": token},
    )

    assert without.status_code == 403
    assert without.json()["code"] == "csrf_failed"
    assert with_token.status_code == 200
    assert User.objects.count() == 1


def test_allauths_own_api_description_is_served(client: Client) -> None:
    assert client.get("/_allauth/openapi.json").status_code == 200


def test_too_many_sign_ups_from_one_place_are_refused_in_plain_words(client: Client) -> None:
    """allauth answers 429 with no words; the middleware adds them (20 a minute)."""
    for n in range(20):
        sign_up(Client(), email=f"g{n}@example.com")

    response = sign_up(client, email="one-more@example.com")

    assert response.status_code == 429
    assert messages(response) == ["You’re going a little fast. Wait a moment, then try again."]


def test_other_answers_without_words_are_left_alone(client: Client) -> None:
    """Only allauth's wordless 409 and 429 get words; its other answers are untouched."""
    response = client.get("/_allauth/browser/v1/auth/session")

    assert response.status_code == 401
    assert "errors" not in response.json()
