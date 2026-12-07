"""The admin's sign-in pages in the Figma design (build E32c).

Figma "05 · Sign in", "05 · Forgot password (reset with a code)" and the mobile sign-in:
the S logo and SAMWAB, a cream card, a serif heading, the shop's wording, and the
same password reset as the main site (allauth's code, the same designed email).
"""

import re
import time
from typing import Any

import pytest
from django.contrib.auth import SESSION_KEY
from django.core import mail
from django.core.cache import cache
from django.test import Client

from apps.users.accounts import two_step
from apps.users.accounts.models import User
from apps.users.accounts.tests.helpers import PASSWORD, make_staff, turn_on_two_step

pytestmark = pytest.mark.django_db

LOGIN = "/admin/login/"
RESET = "/admin/reset-password/"
CODE = "/admin/reset-password/code/"
NEW = "/admin/reset-password/new/"
NEW_PASSWORD = "Saffron-vault-2026"  # noqa: S105 (made up)
SESSION = "account_password_reset_verification"
NO_MATCH = "That email and password don’t match. Try again, or reset your password."


@pytest.fixture(autouse=True)
def _clean_cache(settings: Any) -> Any:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def staff() -> User:
    user: User = make_staff("grace@samwab.com")
    return user


def customer(email: str = "bea@example.com") -> User:
    return User.objects.create_user(email, PASSWORD)


def page(response: Any) -> str:
    return str(response.content.decode())


def sign_in(client: Client, email: str, password: str, **extra: Any) -> Any:
    return client.post(LOGIN, {"username": email, "password": password, **extra})


def assert_in_the_design(html: str) -> None:
    """The frame every sign-in page shares: logo, wordmark, Figma colours, mobile ready."""
    assert 'name="viewport"' in html
    assert "samwab_admin/sign-in.css" in html
    assert "samwab-logo" in html and "SAMWAB" in html
    assert "Every piece here has a passport." in html  # the mobile photo's caption
    assert "SAMWAB Luxury, LLC" in html


def last_code() -> str:
    found = re.search(r"^\s*(\d{6})\s*$", str(mail.outbox[-1].body), re.MULTILINE)
    assert found, mail.outbox[-1].body
    return found.group(1)


def start_reset(client: Client, email: str) -> Any:
    return client.post(RESET, {"email": email})


def age_the_code(client: Client, seconds: int) -> None:
    session = client.session
    state = session[SESSION]
    state["at"] = time.time() - seconds
    session[SESSION] = state
    session.save()


# ---------- the sign-in page ----------


def test_the_sign_in_page_is_the_figma_card(client: Client) -> None:
    response = client.get(LOGIN)
    html = page(response)
    assert response.status_code == 200
    assert_in_the_design(html)
    assert "Sign in" in html and "Welcome back." in html
    assert f'href="{RESET}"' in html and "Forgot password?" in html
    assert 'autocomplete="username"' in html and 'autocomplete="current-password"' in html
    assert "Show password" in html  # the eye button
    assert "Log in →" not in html  # Unfold's own page is gone


def test_a_wrong_password_reads_as_in_figma_and_keeps_the_email(
    client: Client, staff: User
) -> None:
    html = page(sign_in(client, "grace@samwab.com", "not-it-at-all-1"))
    assert NO_MATCH in html
    assert 'value="grace@samwab.com"' in html
    assert SESSION_KEY not in client.session


def test_a_customer_is_told_the_admin_is_for_staff(client: Client) -> None:
    customer()
    html = page(sign_in(client, "bea@example.com", PASSWORD))
    assert "This account can’t open the admin." in html
    assert "Customers sign in on the shop, at samwabluxury.com." in html
    assert SESSION_KEY not in client.session


def test_staff_sign_in_goes_on_to_the_second_step(client: Client, staff: User) -> None:
    turn_on_two_step(staff)
    response = sign_in(client, "grace@samwab.com", PASSWORD, next="/admin/orders/order/")
    assert response.status_code == 302
    assert response["Location"] == "/admin/orders/order/"
    follow = client.get(response["Location"])
    assert follow["Location"].startswith("/admin/two-step/?next=")


def test_five_wrong_passwords_lock_that_email_for_fifteen_minutes(
    client: Client, staff: User
) -> None:
    for _ in range(5):
        sign_in(client, "grace@samwab.com", "not-it-at-all-1")
    response = sign_in(client, "grace@samwab.com", PASSWORD)  # even the right one
    assert response.status_code == 429
    assert "Too many tries. Wait 15 minutes, or reset your password." in page(response)
    assert SESSION_KEY not in client.session
    # Another person is not locked out.
    make_staff("ada@samwab.com")
    assert sign_in(Client(), "ada@samwab.com", PASSWORD).status_code == 302


def test_the_lock_counts_the_email_however_it_is_typed(client: Client, staff: User) -> None:
    for _ in range(5):
        sign_in(client, " Grace@Samwab.com ", "not-it-at-all-1")
    assert sign_in(client, "grace@samwab.com", PASSWORD).status_code == 429


def test_a_good_sign_in_clears_the_count(client: Client, staff: User) -> None:
    for _ in range(4):
        sign_in(client, "grace@samwab.com", "not-it-at-all-1")
    assert sign_in(client, "grace@samwab.com", PASSWORD).status_code == 302
    client.logout()
    for _ in range(4):
        sign_in(client, "grace@samwab.com", "not-it-at-all-1")
    assert sign_in(client, "grace@samwab.com", PASSWORD).status_code == 302


# ---------- forgot password: 1 of 3, the email ----------


def test_reset_step_one_is_in_the_design(client: Client) -> None:
    html = page(client.get(RESET))
    assert_in_the_design(html)
    assert "Reset · 1 of 3" in html
    assert "Reset your password" in html
    assert "We’ll send a 6-digit code to it." in html
    assert "Send code" in html and f'href="{LOGIN}"' in html


def test_reset_step_one_keeps_the_email_typed_on_the_sign_in_page(client: Client) -> None:
    assert 'value="grace@samwab.com"' in page(client.get(RESET, {"email": "grace@samwab.com"}))


def test_reset_sends_the_same_designed_code_email_as_the_main_site(
    client: Client, staff: User
) -> None:
    response = start_reset(client, "grace@samwab.com")
    assert response.status_code == 302 and response["Location"] == CODE
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["grace@samwab.com"]
    assert message.subject == "Your Samwab password reset code"
    html = message.alternatives[0][0]  # type: ignore[attr-defined]
    assert "SAMWAB" in html and "#e8e0d2" in html  # the shared frame's logo and footer
    assert "Here is your code to choose a new Samwab password" in html
    assert "onrender" not in html
    assert re.fullmatch(r"\d{6}", last_code())


def test_an_unknown_email_gets_the_same_next_page(client: Client) -> None:
    response = start_reset(client, "nobody@example.com")
    assert response["Location"] == CODE  # no clue whether the account exists
    assert mail.outbox[0].subject == "No Samwab account for this email"


def test_an_unreadable_email_is_refused(client: Client) -> None:
    response = start_reset(client, "not an email")
    assert response.status_code == 200
    assert "Enter a valid email address" in page(response)
    assert mail.outbox == []


# ---------- 2 of 3, the code ----------


def test_reset_step_two_names_the_email(client: Client, staff: User) -> None:
    start_reset(client, "grace@samwab.com")
    html = page(client.get(CODE))
    assert_in_the_design(html)
    assert "Reset · 2 of 3" in html and "Check your email" in html
    assert "If there’s an account for grace@samwab.com, we’ve sent a 6-digit code." in html
    assert 'autocomplete="one-time-code"' in html
    assert "data-code-boxes" in html


def test_step_two_without_step_one_goes_back(client: Client) -> None:
    assert client.get(CODE)["Location"] == RESET
    assert client.get(NEW)["Location"] == RESET


def test_a_wrong_code_reads_plainly(client: Client, staff: User) -> None:
    start_reset(client, "grace@samwab.com")
    wrong = "000000" if last_code() != "000000" else "111111"
    html = page(client.post(CODE, {"code": wrong}))
    assert "That code doesn’t match. Check the newest email, or send a new code." in html


def test_three_wrong_codes_start_again(client: Client, staff: User) -> None:
    start_reset(client, "grace@samwab.com")
    wrong = "000000" if last_code() != "000000" else "111111"
    client.post(CODE, {"code": wrong})
    client.post(CODE, {"code": wrong})
    response = client.post(CODE, {"code": wrong})
    assert response["Location"] == RESET
    assert "Too many wrong codes. Send a new one." in page(client.get(RESET))


def test_an_expired_code_says_so_in_figma_words(client: Client, staff: User) -> None:
    start_reset(client, "grace@samwab.com")
    code = last_code()
    age_the_code(client, 11 * 60)
    html = page(client.post(CODE, {"code": code}))
    assert "That code has expired. Send a new one; the old code stops working." in html
    assert "Send a new code" in html


def test_a_new_code_waits_a_minute_then_replaces_the_old_one(client: Client, staff: User) -> None:
    start_reset(client, "grace@samwab.com")
    first = last_code()
    response = client.post(CODE, {"resend": "1"})
    assert "Send a new code in" in page(response)
    assert len(mail.outbox) == 1
    age_the_code(client, 61)
    client.post(CODE, {"resend": "1"})
    assert len(mail.outbox) == 2
    second = last_code()
    if first != second:
        assert "doesn’t match" in page(client.post(CODE, {"code": first}))
    assert client.post(CODE, {"code": second})["Location"] == NEW


def test_the_right_code_opens_step_three(client: Client, staff: User) -> None:
    start_reset(client, "grace@samwab.com")
    response = client.post(CODE, {"code": last_code()})
    assert response["Location"] == NEW
    html = page(client.get(NEW))
    assert "Reset · 3 of 3" in html and "Choose a new password" in html
    assert "For grace@samwab.com." in html
    for rule in ("At least 8 characters", "A letter and a number", "Not the same as your email"):
        assert rule in html
    assert 'autocomplete="new-password"' in html
    assert client.get(CODE)["Location"] == NEW  # the code step is done


# ---------- 3 of 3, the new password ----------


def reach_step_three(client: Client, email: str) -> None:
    start_reset(client, email)
    client.post(CODE, {"code": last_code()})


def test_a_weak_or_unmatched_password_reads_plainly(client: Client, staff: User) -> None:
    reach_step_three(client, "grace@samwab.com")
    html = page(client.post(NEW, {"password1": "short", "password2": "short"}))
    assert "at least 8 characters" in html.lower()
    html = page(client.post(NEW, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD + "x"}))
    assert "The two passwords don’t match." in html
    staff.refresh_from_db()
    assert staff.check_password(PASSWORD)


def test_staff_are_signed_in_and_sent_to_the_second_step(client: Client, staff: User) -> None:
    turn_on_two_step(staff)
    other_device = Client()
    other_device.force_login(staff)
    for _ in range(4):
        sign_in(Client(), "grace@samwab.com", "not-it-at-all-1")
    reach_step_three(client, "grace@samwab.com")
    response = client.post(NEW, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD})
    assert response["Location"] == "/admin/"
    staff.refresh_from_db()
    assert staff.check_password(NEW_PASSWORD)
    assert client.session[SESSION_KEY] == str(staff.pk)
    assert SESSION not in client.session
    verify = client.get("/admin/", follow=True)
    assert verify.redirect_chain[-1][0].startswith("/admin/two-step/")
    assert "Password changed. You’re signed in, and other devices were signed out." in page(verify)
    assert not two_step.has_passed(verify.wsgi_request)
    # The other device is signed out (Django checks the password on every request).
    assert other_device.get("/admin/")["Location"].startswith(LOGIN)
    # The wrong-password count is cleared: one more wrong try is not a lock.
    sign_in(Client(), "grace@samwab.com", "not-it-at-all-1")
    assert sign_in(Client(), "grace@samwab.com", NEW_PASSWORD).status_code == 302


def test_a_customer_resetting_here_is_sent_to_the_shop(client: Client) -> None:
    user = customer()
    reach_step_three(client, "bea@example.com")
    response = client.post(NEW, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD})
    assert response.status_code == 200
    html = page(response)
    assert "Password changed." in html and "samwabluxury.com" in html
    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)
    assert SESSION_KEY not in client.session


# ---------- the second step and signing out, in the same design ----------


def test_the_two_step_pages_share_the_design(client: Client, staff: User) -> None:
    client.force_login(staff)
    setup = page(client.get("/admin/two-step/setup/"))
    assert_in_the_design(setup)
    assert "Protect your staff account." in setup and "<svg" in setup
    turn_on_two_step(staff)
    verify = page(client.get("/admin/two-step/"))
    assert_in_the_design(verify)
    assert "One more step." in verify and "data-code-boxes" in verify
    assert "Use a recovery code" in verify
    recovery = page(client.get("/admin/two-step/", {"recovery": "1"}))
    assert "Recovery code" in recovery and "data-code-boxes" not in recovery


def test_signing_out_shows_the_designed_page(client: Client, staff: User) -> None:
    client.force_login(staff)
    response = client.post("/admin/logout/")
    html = page(response)
    assert response.status_code == 200
    assert_in_the_design(html)
    assert "You’re signed out." in html and f'href="{LOGIN}"' in html
    assert SESSION_KEY not in client.session


def test_the_sign_in_pages_need_no_second_step(client: Client, staff: User) -> None:
    """A staff member half signed in (no second step yet) can still reset a password."""
    client.force_login(staff)
    assert client.get(RESET).status_code == 200


def test_an_expired_admin_sign_in_says_what_to_do() -> None:
    """Not Django's bare "403 Forbidden" (seen from a phone on 7 Dec): build A1."""
    client = Client(enforce_csrf_checks=True)

    response = client.post("/admin/login/", {"username": "a@example.com", "password": "x"})

    page = response.content.decode()
    assert response.status_code == 403
    assert "This page expired." in page
    assert 'href="/admin/login/"' in page  # "Open the page again"
    assert "Forbidden" not in page
