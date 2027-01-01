"""An email to the account owner when a delivery address is added or changed."""

from typing import Any

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.test import Client, RequestFactory

from apps.users.accounts.tests.helpers import post
from apps.users.addresses import services
from apps.users.addresses.tests.helpers import make_address, make_user

pytestmark = pytest.mark.django_db

SUBJECT_START = "A delivery address was"


def alerts() -> list[Any]:
    return [m for m in mail.outbox if m.subject.startswith(SUBJECT_START)]


def a_request() -> HttpRequest:
    return RequestFactory().get("/")


def signed_in(email: str = "ada@example.com") -> Client:
    make_user(email)
    client = Client()
    post(client, "/login", {"email": email, "password": "correct-horse-battery-9"})
    return client


def test_adding_an_address_emails_the_owner(
    django_capture_on_commit_callbacks: Any, settings: Any
) -> None:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    user = make_user()

    with django_capture_on_commit_callbacks(execute=True):
        make_address(user, request=a_request(), city="Ikeja", region="Lagos")

    [alert] = alerts()
    html = alert.alternatives[0][0]
    assert alert.to == ["ada@example.com"]
    assert alert.subject == "A delivery address was added on your Samwab account"
    for body in (alert.body, html):
        assert "Ikeja, Lagos" in body
        assert "https://samwabluxury.com/my-vault/profile/security" in body
        assert "12 Admiralty Way" not in body  # never the street
        assert "Adaeze Obi" not in body
        assert "106104" not in body
    assert "If this wasn't you, check your account security" in alert.body


def test_changing_an_address_emails_the_owner(django_capture_on_commit_callbacks: Any) -> None:
    address = make_address()

    with django_capture_on_commit_callbacks(execute=True):
        services.update_address(address, request=a_request(), city="Abuja", region="FCT")

    [alert] = alerts()
    assert alert.subject == "A delivery address was changed on your Samwab account"
    assert "Abuja, FCT" in alert.body


def test_a_place_without_a_state_shows_the_city_only(
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        make_address(request=a_request(), city="Ikeja", region="")

    [alert] = alerts()
    assert "Ikeja" in alert.body
    assert "Ikeja," not in alert.body


def test_changing_only_the_default_sends_nothing(
    django_capture_on_commit_callbacks: Any,
) -> None:
    user = make_user()
    make_address(user)
    second = make_address(user)

    with django_capture_on_commit_callbacks(execute=True):
        services.update_address(second, request=a_request(), is_default=True)

    assert alerts() == []


def test_changing_the_default_and_a_detail_together_sends_one_email(
    django_capture_on_commit_callbacks: Any,
) -> None:
    user = make_user()
    make_address(user)
    second = make_address(user)

    with django_capture_on_commit_callbacks(execute=True):
        services.update_address(second, request=a_request(), is_default=True, city="Abuja")

    assert len(alerts()) == 1


def test_saving_the_same_values_again_sends_nothing(
    django_capture_on_commit_callbacks: Any,
) -> None:
    address = make_address()

    with django_capture_on_commit_callbacks(execute=True):
        services.update_address(address, request=a_request(), city=address.city)

    assert alerts() == []


def test_without_a_request_the_owner_is_still_emailed(
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        make_address()

    [alert] = alerts()
    assert alert.to == ["ada@example.com"]


def test_a_failed_add_sends_nothing(django_capture_on_commit_callbacks: Any) -> None:
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(ValidationError):
        make_address(request=a_request(), country="Nigeria")

    assert alerts() == []


def test_a_failed_change_sends_nothing(django_capture_on_commit_callbacks: Any) -> None:
    address = make_address()

    with django_capture_on_commit_callbacks(execute=True), pytest.raises(ValidationError):
        services.update_address(address, request=a_request(), city="")

    assert alerts() == []


def test_the_add_endpoint_emails_the_owner(django_capture_on_commit_callbacks: Any) -> None:
    client = signed_in()
    new = {"recipient_name": "Adaeze Obi", "line1": "12 Admiralty Way", "city": "Ikeja"}

    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            "/api/v1/me/addresses/",
            {**new, "region": "Lagos", "country": "NG"},
            content_type="application/json",
        )

    assert response.status_code == 201
    [alert] = alerts()
    assert "Ikeja, Lagos" in alert.body
    assert "12 Admiralty Way" not in alert.body


def test_the_change_endpoint_emails_the_owner(django_capture_on_commit_callbacks: Any) -> None:
    client = signed_in()
    address = make_address(make_user())

    with django_capture_on_commit_callbacks(execute=True):
        response = client.patch(
            f"/api/v1/me/addresses/{address.pk}/",
            {"city": "Abuja", "region": "FCT"},
            content_type="application/json",
        )

    assert response.status_code == 200
    [alert] = alerts()
    assert "Abuja, FCT" in alert.body
