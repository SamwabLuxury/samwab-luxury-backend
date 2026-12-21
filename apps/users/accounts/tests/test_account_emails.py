"""Account emails in Samwab's own words and look (build E32a).

The sign-in library's default emails said "...register an account on
samwab-luxury-backnd.onrender.com": through the site's forwarding the API sees the
Render address and the library printed it. These are now our own emails (plain text
and HTML, in the order emails' colours) and never show a server address: links go to
``FRONTEND_URL`` (samwabluxury.com).
"""

from typing import Any

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import Client, override_settings

from apps.users.accounts.models import User
from apps.users.accounts.tests.helpers import last_code
from apps.users.addresses.tests.helpers import make_user

SIGNUP = "/_allauth/browser/v1/auth/signup"
RESET = "/_allauth/browser/v1/auth/password/request"
RENDER_HOST = "samwab-luxury-backnd.onrender.com"
SITE = "https://samwabluxury.com"

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_site")]


@pytest.fixture
def _site(settings: Any) -> None:
    """As on the live site: the API is reached through the forwarding, under the
    Render host, and the site's own address is samwabluxury.com."""
    settings.FRONTEND_URL = SITE
    settings.ALLOWED_HOSTS = [RENDER_HOST, "testserver"]


def post(client: Client, path: str, body: dict[str, str]) -> Any:
    # As through the site's forwarding: the API sees the Render host.
    return client.post(
        path, data=body, content_type="application/json", secure=True, HTTP_HOST=RENDER_HOST
    )


def html_of(message: Any) -> str:
    assert isinstance(message, EmailMultiAlternatives)
    [(html, kind)] = message.alternatives
    assert kind == "text/html"
    return str(html)


def assert_samwab_email(message: Any) -> None:
    """What every account email must be: no server address, our link, our name."""
    text, html = str(message.body), html_of(message)
    for part in (message.subject, text, html):
        assert "onrender" not in part
        assert "testserver" not in part
        assert "://example.com" not in part  # Django's default site, as a link
    assert "samwabluxury.com" in text
    assert f'href="{SITE}"' in html
    assert "SAMWAB Luxury, LLC" in text
    assert "SAMWAB Luxury, LLC" in html
    assert "1086 Sapphire Ln, Pingree Grove, IL 60140" in text
    assert "1086 Sapphire Ln, Pingree Grove, IL 60140" in html
    # E61: the designer's logo, from the site (email apps don't show SVG), named when blocked.
    assert f'<img src="{SITE}/brand/samwab-logo-horizontal-ink.png"' in html
    assert 'alt="SAMWAB"' in html


# ---------- The sign-up code ----------


def test_the_sign_up_code_email(client: Client) -> None:
    post(client, SIGNUP, {"email": "ada@example.com"})

    [message] = mail.outbox
    assert message.subject == "Your Samwab sign-up code"
    code = last_code()
    assert "Here is your code to finish creating your Samwab account" in message.body
    assert "It works for 15 minutes" in message.body
    assert code in html_of(message)
    assert_samwab_email(message)


def test_the_code_email_sent_again_is_the_same_email() -> None:
    from django.test import RequestFactory

    from apps.users.accounts import email_codes

    user = User.objects.create_user("bea@example.com", "correct-horse-battery-9")
    request = RequestFactory().post("/", HTTP_HOST=RENDER_HOST)

    email_codes.send(user, request)

    [message] = mail.outbox
    assert message.subject == "Your Samwab sign-up code"
    assert_samwab_email(message)


# ---------- Password reset ----------


def test_the_password_reset_code_email(client: Client) -> None:
    make_user("ada@example.com")
    mail.outbox.clear()

    post(client, RESET, {"email": "ada@example.com"})

    [message] = mail.outbox
    assert message.subject == "Your Samwab password reset code"
    code = last_code()
    assert "It works for 10 minutes" in message.body
    assert "If you didn't ask to reset your password, you can ignore this email" in message.body
    assert code in html_of(message)
    assert_samwab_email(message)


def test_a_reset_for_an_email_with_no_account(client: Client) -> None:
    post(client, RESET, {"email": "nobody@example.com"})

    [message] = mail.outbox
    assert message.subject == "No Samwab account for this email"
    assert "nobody@example.com" in message.body
    assert "Create an account" in message.body
    assert_samwab_email(message)


# ---------- Already has an account ----------


def test_the_account_already_exists_email() -> None:
    from allauth.account.adapter import get_adapter
    from allauth.core import context
    from django.test import RequestFactory

    request = RequestFactory().get("/", HTTP_HOST=RENDER_HOST)
    with context.request_context(request):
        get_adapter(request).send_account_already_exists_mail("ada@example.com")

    [message] = mail.outbox
    assert message.subject == "You already have a Samwab account"
    assert "Sign in with your password" in message.body
    assert "Forgot password" in message.body
    assert_samwab_email(message)


# ---------- The guard ----------


@override_settings(FRONTEND_URL="https://shop.example.org")
def test_links_follow_the_frontend_setting(client: Client) -> None:
    post(client, SIGNUP, {"email": "ada@example.com"})

    [message] = mail.outbox
    assert "shop.example.org" in message.body
    assert 'href="https://shop.example.org"' in html_of(message)


def test_the_libraries_default_wording_is_gone(client: Client) -> None:
    post(client, SIGNUP, {"email": "ada@example.com"})
    post(client, RESET, {"email": "nobody@example.com"})

    for message in mail.outbox:
        assert "has given your email address" not in message.body
        assert "in our database" not in message.body
        assert not message.subject.startswith("Samwab: ")
