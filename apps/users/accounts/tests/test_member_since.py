"""Build E37: ``date_joined`` on ``GET /api/v1/me/``, for "Member since" on her profile."""

from datetime import UTC, datetime

import pytest
from django.test import Client

from apps.users.accounts.models import User

pytestmark = pytest.mark.django_db

ME_URL = "/api/v1/me/"


@pytest.fixture
def ada() -> User:
    user = User.objects.create_user("ada@example.com", "correct-horse-battery-9")
    joined = datetime(2026, 11, 14, 9, 30, tzinfo=UTC)
    User.objects.filter(pk=user.pk).update(created_at=joined)
    user.refresh_from_db()
    return user


def test_it_is_when_her_account_was_made(client: Client, ada: User) -> None:
    client.force_login(ada)

    assert client.get(ME_URL).json()["date_joined"] == "2026-11-14T09:30:00Z"


def test_she_cannot_change_it(client: Client, ada: User) -> None:
    client.force_login(ada)

    response = client.patch(
        ME_URL, data={"date_joined": "2020-01-01T00:00:00Z"}, content_type="application/json"
    )

    assert response.status_code == 200
    assert response.json()["date_joined"] == "2026-11-14T09:30:00Z"
    ada.refresh_from_db()
    assert ada.created_at == datetime(2026, 11, 14, 9, 30, tzinfo=UTC)


def test_it_is_described_for_the_web_app(client: Client) -> None:
    schema = client.get("/api/v1/schema/", HTTP_ACCEPT="application/json").json()

    field = schema["components"]["schemas"]["Me"]["properties"]["date_joined"]
    assert field["readOnly"] is True and field["format"] == "date-time"
    assert "Member since" in field["description"]
