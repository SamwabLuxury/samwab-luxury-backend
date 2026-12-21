"""Build E56: "New sign-in to your Samwab account" for a device her account hasn't used."""

from datetime import timedelta
from typing import Any

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.test import Client

from apps.users.accounts import sign_in_alert
from apps.users.accounts.models import User
from apps.users.accounts.sign_in_alert import device_name
from apps.users.accounts.tests.helpers import PASSWORD, post

pytestmark = pytest.mark.django_db

CHROME_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
)
CHROME_MAC_NEWER = CHROME_MAC.replace("Chrome/131.0", "Chrome/133.0")
SAFARI_IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/26.2 Mobile/15E148 Safari/604.1"
)


@pytest.fixture
def ada() -> User:
    user = User.objects.create_user("ada@example.com", PASSWORD, first_name="Ada")
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def sign_in(agent: str, django_capture_on_commit_callbacks: Any) -> Client:
    browser = Client(HTTP_USER_AGENT=agent)
    with django_capture_on_commit_callbacks(execute=True):
        post(browser, "/login", {"email": "ada@example.com", "password": PASSWORD})
    return browser


def alerts() -> list[Any]:
    return [m for m in mail.outbox if m.subject == "New sign-in to your Samwab account"]


def test_her_first_sign_in_sends_nothing(
    ada: User, django_capture_on_commit_callbacks: Any
) -> None:
    sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    assert alerts() == []


def test_the_same_device_again_sends_nothing_even_after_a_browser_update(
    ada: User, django_capture_on_commit_callbacks: Any
) -> None:
    sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    sign_in(CHROME_MAC_NEWER, django_capture_on_commit_callbacks)
    assert alerts() == []


def test_a_new_device_emails_her_which_and_when_with_the_way_to_act(
    ada: User, django_capture_on_commit_callbacks: Any, settings: Any
) -> None:
    """The lead, 18 Dec: signed in on his phone and laptop at once, and heard nothing."""
    settings.FRONTEND_URL = "https://samwabluxury.com"
    sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    phone = sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)

    [alert] = alerts()
    assert alert.to == ["ada@example.com"]
    text = alert.body
    assert "Safari on iPhone" in text
    assert "Chicago time" in text
    assert "Was this you?" in text
    assert "https://samwabluxury.com/my-vault/profile/security" in text
    html = alert.alternatives[0][0]
    assert "Check where you’re signed in" in html
    assert "https://samwabluxury.com/my-vault/profile/security" in html
    assert "127.0.0.1" not in text and "127.0.0.1" not in html  # never her IP address
    assert phone.get("/api/v1/me/").status_code == 200  # the sign-in itself goes ahead

    # Once known, that phone is quiet.
    sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)
    assert len(alerts()) == 1


def test_a_device_not_seen_for_six_months_counts_as_new(
    ada: User, django_capture_on_commit_callbacks: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)
    sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    assert timedelta(days=180) == sign_in_alert.REMEMBER
    # The audit log can't be back-dated (append-only), so the window shrinks instead.
    monkeypatch.setattr(sign_in_alert, "REMEMBER", timedelta(0))
    sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)
    assert len(alerts()) == 2  # the Mac at first, then the long-unseen iPhone


def test_the_alerts_can_be_turned_off(
    ada: User, django_capture_on_commit_callbacks: Any, settings: Any
) -> None:
    settings.SIGN_IN_ALERTS = False
    sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)
    assert alerts() == []


@pytest.mark.parametrize(
    ("agent", "name"),
    [
        (SAFARI_IPHONE, "Safari on iPhone"),
        (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 26_4_2 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) CriOS/159.0.8154.57 Mobile/15E148 Safari/604.1",
            "Chrome on iPhone",
        ),
        (CHROME_MAC, "Chrome on Mac"),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/158.0.0.0 Safari/537.36",
            "Chrome on Windows",
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
            "Edge on Windows",
        ),
        (
            "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) "
            "SamsungBrowser/25.0 Chrome/121.0 Mobile Safari/537.36",
            "Samsung Internet on Android",
        ),
        (
            "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Firefox on Linux",
        ),
        ("python-requests/2.32", "An unknown browser"),
        ("", "An unknown browser"),
    ],
)
def test_devices_are_named_by_browser_and_system(agent: str, name: str) -> None:
    assert device_name(agent) == name


# ---------- E61: "Was this you?" on her security page ----------

NEW_SIGN_IN = "/api/v1/me/new-sign-in/"


def test_nothing_to_ask_without_a_new_device(
    ada: User, django_capture_on_commit_callbacks: Any
) -> None:
    laptop = sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    sign_in(CHROME_MAC_NEWER, django_capture_on_commit_callbacks)
    assert laptop.get(NEW_SIGN_IN).json() == {"device": None, "at": None}


def test_a_new_device_is_asked_about_until_she_says_it_was_her(
    ada: User, django_capture_on_commit_callbacks: Any
) -> None:
    laptop = sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)

    asked = laptop.get(NEW_SIGN_IN).json()
    assert asked["device"] == "Safari on iPhone"
    assert asked["at"]

    assert laptop.post(f"{NEW_SIGN_IN}confirm/").status_code == 204
    assert laptop.get(NEW_SIGN_IN).json() == {"device": None, "at": None}


def test_a_later_new_device_is_asked_about_again(
    ada: User, django_capture_on_commit_callbacks: Any
) -> None:
    laptop = sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)
    laptop.post(f"{NEW_SIGN_IN}confirm/")
    firefox = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
    sign_in(firefox, django_capture_on_commit_callbacks)
    assert laptop.get(NEW_SIGN_IN).json()["device"] == "Firefox on Windows"


def test_after_seven_days_it_is_no_longer_asked(
    ada: User, django_capture_on_commit_callbacks: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    laptop = sign_in(CHROME_MAC, django_capture_on_commit_callbacks)
    sign_in(SAFARI_IPHONE, django_capture_on_commit_callbacks)
    monkeypatch.setattr(sign_in_alert, "ASK_FOR", timedelta(seconds=0))
    assert laptop.get(NEW_SIGN_IN).json()["device"] is None


def test_signed_out_is_refused(client: Client) -> None:
    assert client.get(NEW_SIGN_IN).status_code in (401, 403)
