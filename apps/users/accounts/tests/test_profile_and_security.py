"""Build E35: the profile, changing the email, recent activity and signed-in devices.

Figma 06 "Profile + edit profile" and 07 "Sign-in and security" (read 7 Dec).
"""

from datetime import timedelta
from typing import Any

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa import signals as mfa_signals
from allauth.mfa.models import Authenticator
from django.core import mail
from django.test import Client, RequestFactory
from django.utils import timezone

from apps.inventory.catalog.tests.helpers import make_brand
from apps.platform.audit.models import AuditEvent
from apps.users.accounts.models import EmailCode, FollowedHouse, User
from apps.users.accounts.tests.helpers import PASSWORD, last_code, post, sign_up
from apps.users.addresses.tests.helpers import make_address

pytestmark = pytest.mark.django_db

ME = "/api/v1/me/"
CHANGE = "/api/v1/me/email/change/"
CONFIRM = "/api/v1/me/email/change/confirm/"
ACTIVITY = "/api/v1/me/activity/"
SESSIONS = "/_allauth/browser/v1/auth/sessions"
CHROME_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) Chrome/131.0 Safari/537.36"


@pytest.fixture
def ada() -> User:
    user = User.objects.create_user("ada@example.com", PASSWORD, first_name="Ada")
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


@pytest.fixture
def ada_client(client: Client, ada: User) -> Client:
    client.force_login(ada)
    return client


def patch(client: Client, data: dict[str, Any]) -> Any:
    return client.patch(ME, data=data, content_type="application/json")


def send(client: Client, url: str, data: dict[str, Any]) -> Any:
    return client.post(url, data=data, content_type="application/json")


def age_codes(user: User, seconds: int = 61) -> None:
    """Move her codes into the past, past the once-a-minute limit."""
    EmailCode.objects.filter(user=user).update(
        created_at=timezone.now() - timedelta(seconds=seconds)
    )


# ---------- the profile's new details ----------


def test_she_saves_her_whatsapp_number_and_name_on_receipts(ada_client: Client) -> None:
    response = patch(ada_client, {"whatsapp_number": "+13125550142", "receipt_name": "Bello Ltd"})

    assert response.status_code == 200
    assert response.json()["whatsapp_number"] == "+13125550142"
    assert response.json()["receipt_name"] == "Bello Ltd"


@pytest.mark.parametrize("number", ["3125550142", "+0123456789", "+1 312 555 0142", "+1"])
def test_a_whatsapp_number_must_be_in_international_form(ada_client: Client, number: str) -> None:
    response = patch(ada_client, {"whatsapp_number": number})

    assert response.status_code == 400
    assert "whatsapp_number" in str(response.json())


def test_her_billing_address_is_one_of_her_saved_addresses(ada_client: Client, ada: User) -> None:
    hers = make_address(ada, region="IL", city="Chicago", country="US", postal_code="60611")

    response = patch(ada_client, {"billing_address": str(hers.pk)})
    assert response.status_code == 200
    assert response.json()["billing_address"] == str(hers.pk)

    cleared = patch(ada_client, {"billing_address": None})
    assert cleared.json()["billing_address"] is None


def test_someone_elses_address_reads_like_one_that_does_not_exist(ada_client: Client) -> None:
    other = User.objects.create_user("bo@example.com", PASSWORD)
    theirs = make_address(other)

    someone_elses = patch(ada_client, {"billing_address": str(theirs.pk)})
    unknown = patch(ada_client, {"billing_address": "01a2489a-0000-7000-8000-000000000000"})

    assert someone_elses.status_code == unknown.status_code == 400
    assert someone_elses.json()["errors"] == unknown.json()["errors"]


def test_she_follows_houses_by_slug_and_the_list_replaces(ada_client: Client) -> None:
    make_brand("Hermès")
    make_brand("Chanel")
    make_brand("Rolex")

    first = patch(ada_client, {"followed_houses": ["rolex", "hermes", "hermes"]})
    assert first.status_code == 200
    assert first.json()["followed_houses"] == ["hermes", "rolex"]  # by name, A to Z

    second = patch(ada_client, {"followed_houses": ["chanel"]})
    assert second.json()["followed_houses"] == ["chanel"]
    assert FollowedHouse.objects.count() == 1


def test_an_unknown_house_changes_nothing(ada_client: Client) -> None:
    make_brand("Chanel")
    patch(ada_client, {"followed_houses": ["chanel"]})

    response = patch(ada_client, {"followed_houses": ["chanel", "made-up-house"]})

    assert response.status_code == 400
    assert "made-up-house" in str(response.json())
    assert ada_client.get(ME).json()["followed_houses"] == ["chanel"]


# ---------- changing her email ----------


def test_the_code_goes_to_the_new_address_and_nothing_changes_yet(
    ada_client: Client, ada: User
) -> None:
    response = send(ada_client, CHANGE, {"email": "Ada.New@Example.com"})

    assert response.status_code == 202
    assert response.json()["sent_to"] == "ada.new@example.com"
    assert mail.outbox[-1].to == ["ada.new@example.com"]
    assert "Confirm your new email" in str(mail.outbox[-1].alternatives[0][0])  # type: ignore[union-attr]
    ada.refresh_from_db()
    assert ada.email == "ada@example.com"


def test_the_code_moves_her_account_and_tells_the_old_address(
    ada_client: Client, ada: User, django_capture_on_commit_callbacks: Any
) -> None:
    send(ada_client, CHANGE, {"email": "ada.new@example.com"})

    with django_capture_on_commit_callbacks(execute=True):
        response = send(ada_client, CONFIRM, {"code": last_code()})

    assert response.status_code == 200
    assert response.json()["email"] == "ada.new@example.com"
    assert response.json()["email_verified"] is True
    ada.refresh_from_db()
    assert ada.email == "ada.new@example.com"
    assert list(
        EmailAddress.objects.filter(user=ada).values_list("email", "verified", "primary")
    ) == [("ada.new@example.com", True, True)]
    notice = mail.outbox[-1]
    assert notice.to == ["ada@example.com"]
    assert "ada.new@example.com" in str(notice.body)
    event = AuditEvent.objects.get(action="accounts.user.email_changed")
    assert event.changes == {"email": {"from": "ada@example.com", "to": "ada.new@example.com"}}


def test_she_signs_in_with_the_new_email_afterwards(
    ada_client: Client, ada: User, client: Client
) -> None:
    send(ada_client, CHANGE, {"email": "ada.new@example.com"})
    send(ada_client, CONFIRM, {"code": last_code()})
    fresh = Client()

    old = post(fresh, "/login", {"email": "ada@example.com", "password": PASSWORD})
    new = post(fresh, "/login", {"email": "ada.new@example.com", "password": PASSWORD})

    assert old.status_code == 400
    assert new.status_code == 200


def test_a_wrong_code_uses_a_try_and_changes_nothing(ada_client: Client, ada: User) -> None:
    send(ada_client, CHANGE, {"email": "ada.new@example.com"})
    code = last_code()
    wrong = "000000" if code != "000000" else "111111"

    response = send(ada_client, CONFIRM, {"code": wrong})

    assert response.status_code == 422
    assert response.json()["code"] == "incorrect_code"
    assert EmailCode.objects.get(email="ada.new@example.com").attempts == 1
    ada.refresh_from_db()
    assert ada.email == "ada@example.com"


def test_the_same_email_or_one_already_taken_is_refused(ada_client: Client) -> None:
    User.objects.create_user("bo@example.com", PASSWORD)

    same = send(ada_client, CHANGE, {"email": "ADA@example.com"})
    taken = send(ada_client, CHANGE, {"email": "Bo@example.com"})

    assert (same.status_code, same.json()["code"]) == (422, "same_email")
    assert (taken.status_code, taken.json()["code"]) == (409, "email_taken")
    assert mail.outbox == []


def test_an_address_taken_while_she_waited_is_refused_at_the_end(
    ada_client: Client, ada: User
) -> None:
    send(ada_client, CHANGE, {"email": "ada.new@example.com"})
    code = last_code()
    User.objects.create_user("ada.new@example.com", PASSWORD)

    response = send(ada_client, CONFIRM, {"code": code})

    assert (response.status_code, response.json()["code"]) == (409, "email_taken")
    ada.refresh_from_db()
    assert ada.email == "ada@example.com"


def test_a_change_code_never_verifies_her_current_email(client: Client) -> None:
    sign_up(client, "ada@example.com")  # unverified, signed in
    ada = User.objects.get(email="ada@example.com")
    age_codes(ada)
    send(client, CHANGE, {"email": "ada.new@example.com"})

    response = send(client, "/api/v1/me/email/verify/", {"code": last_code()})

    assert response.status_code == 422
    assert response.json()["code"] == "code_expired"
    assert not EmailAddress.objects.filter(email="ada@example.com", verified=True).exists()


def test_sending_codes_keeps_the_once_a_minute_limit(ada_client: Client) -> None:
    send(ada_client, CHANGE, {"email": "ada.new@example.com"})

    again = send(ada_client, CHANGE, {"email": "ada.other@example.com"})

    assert (again.status_code, again.json()["code"]) == (429, "code_too_soon")


def test_changing_the_email_needs_her_to_be_signed_in(client: Client) -> None:
    assert send(client, CHANGE, {"email": "x@example.com"}).status_code in (401, 403)
    assert send(client, CONFIRM, {"code": "123456"}).status_code in (401, 403)


# ---------- recent activity ----------


def test_signing_in_is_recorded_with_the_device(ada: User) -> None:
    browser = Client(HTTP_USER_AGENT=CHROME_MAC)
    post(browser, "/login", {"email": "ada@example.com", "password": PASSWORD})

    events = browser.get(ACTIVITY).json()

    assert events[0]["kind"] == "signed_in"
    assert events[0]["device"] == CHROME_MAC
    assert set(events[0]) == {"kind", "at", "device"}  # never her IP address


def test_activity_lists_password_and_email_changes_newest_first(ada_client: Client) -> None:
    changed = ada_client.post(
        "/_allauth/browser/v1/account/password/change",
        data={"current_password": PASSWORD, "new_password": "another-horse-battery-7"},
        content_type="application/json",
    )
    assert changed.status_code == 200
    send(ada_client, CHANGE, {"email": "ada.new@example.com"})
    send(ada_client, CONFIRM, {"code": last_code()})

    kinds = [event["kind"] for event in ada_client.get(ACTIVITY).json()]

    assert kinds[:2] == ["email_changed", "password_changed"]


def test_two_step_on_and_off_are_recorded(ada: User) -> None:
    request = RequestFactory().get("/", HTTP_USER_AGENT=CHROME_MAC)
    for kind, signal in [
        ("totp", mfa_signals.authenticator_added),
        ("recovery_codes", mfa_signals.authenticator_added),
        ("totp", mfa_signals.authenticator_removed),
    ]:
        signal.send(
            sender=Authenticator, request=request, user=ada, authenticator=Authenticator(type=kind)
        )

    actions = list(
        AuditEvent.objects.filter(object_id=ada.pk)
        .order_by("occurred_at")
        .values_list("action", flat=True)
    )
    assert actions == [
        "accounts.user.two_step_on",
        "accounts.user.recovery_codes_made",
        "accounts.user.two_step_off",
    ]


def test_she_sees_only_her_own_activity(ada: User) -> None:
    for email in ("ada@example.com", "bo@example.com"):
        if email != "ada@example.com":
            User.objects.create_user(email, PASSWORD)
        post(Client(), "/login", {"email": email, "password": PASSWORD})
    bo = Client()
    post(bo, "/login", {"email": "bo@example.com", "password": PASSWORD})

    assert len(bo.get(ACTIVITY).json()) == 2  # her two sign-ins only


# ---------- signed-in devices (allauth.usersessions) ----------


def test_she_sees_her_devices_and_signs_the_others_out(ada: User) -> None:
    laptop = Client(HTTP_USER_AGENT=CHROME_MAC)
    phone = Client(HTTP_USER_AGENT="Mozilla/5.0 (iPhone) Safari/604.1")
    post(laptop, "/login", {"email": "ada@example.com", "password": PASSWORD})
    post(phone, "/login", {"email": "ada@example.com", "password": PASSWORD})

    sessions = laptop.get(SESSIONS).json()["data"]
    assert len(sessions) == 2
    others = [session["id"] for session in sessions if not session["is_current"]]

    signed_out = laptop.delete(SESSIONS, data={"sessions": others}, content_type="application/json")

    assert signed_out.status_code == 200
    assert phone.get(ME).status_code in (401, 403)
    assert laptop.get(ME).status_code == 200
