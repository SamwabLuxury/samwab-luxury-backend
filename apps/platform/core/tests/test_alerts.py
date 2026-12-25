"""Error alerts (build E74): each new kind of error emails ERROR_ALERT_EMAIL, at most once
an hour, with nothing personal in it."""

import logging
from typing import Any

import pytest
from django.core import mail
from django.core.cache import cache
from django.test import Client, override_settings

from apps.platform.core import alerts

pytestmark = pytest.mark.urls("apps.platform.core.tests.urls_errors")
TO = "dev@samwabluxury.com"


@pytest.fixture(autouse=True)
def _alerts_on(settings: Any) -> None:
    settings.ERROR_ALERT_EMAIL = TO
    alerts._sent_here.clear()


def crash_in_a_job(logger_name: str = "apps.shop.orders.jobs") -> None:
    try:
        raise ValueError("ada@example.com could not be charged")
    except ValueError:
        logging.getLogger(logger_name).exception(
            "job %s failed for %s", "expire", "ada@example.com"
        )


def test_a_crash_in_a_request_emails_where_it_happened_and_nothing_personal() -> None:
    client = Client(raise_request_exception=False)

    response = client.get("/api/v1/crash/")

    assert response.status_code == 500
    (email,) = mail.outbox
    assert email.to == [TO]
    assert email.subject.startswith("Samwab error: RuntimeError in apps/platform/core/tests/")
    assert "Request: GET /api/v1/crash/, answered 500" in email.body
    assert f"Request ID: {response['X-Request-ID']}" in email.body
    assert "secret-database-password" not in f"{email.subject} {email.body}"  # the exception's text


def test_a_logged_exception_names_the_place_and_pattern_but_never_the_text() -> None:
    crash_in_a_job()

    (email,) = mail.outbox
    assert "Where: apps/platform/core/tests/test_alerts.py:" in email.body
    assert "Error: ValueError" in email.body
    assert "Message pattern: job %s failed for %s" in email.body
    assert "Request: (not in a request)" in email.body
    assert "ada@example.com" not in f"{email.subject} {email.body}"


def test_the_same_kind_of_error_is_emailed_once_an_hour() -> None:
    for _ in range(3):
        crash_in_a_job()
    crash_in_a_job("apps.money.payments.services")  # another kind: its own email

    assert len(mail.outbox) == 2


def test_once_the_hour_has_passed_it_is_emailed_again() -> None:
    crash_in_a_job()
    cache.clear()  # what the hour's end does to the shared count
    crash_in_a_job()

    assert len(mail.outbox) == 2


def test_without_the_shared_cache_each_process_still_sends_only_once(monkeypatch: Any) -> None:
    def broken(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("database down")

    monkeypatch.setattr(cache, "add", broken)

    crash_in_a_job()
    crash_in_a_job()

    assert len(mail.outbox) == 1


def test_warnings_and_internet_noise_send_nothing() -> None:
    logging.getLogger("apps.shop.orders").warning("a hold ran out")
    logging.getLogger("django.security.DisallowedHost").error("Invalid HTTP_HOST header")

    assert mail.outbox == []


@override_settings(ERROR_ALERT_EMAIL="")
def test_without_an_address_nothing_is_sent() -> None:
    crash_in_a_job()

    assert mail.outbox == []


def test_a_failure_to_send_never_raises_or_loops(monkeypatch: Any) -> None:
    calls = []

    def failing(*args: Any, **kwargs: Any) -> int:
        calls.append(1)
        logging.getLogger("apps.platform.core.mail").error("Resend refused the email")
        raise OSError("no network")

    monkeypatch.setattr("django.core.mail.send_mail", failing)

    crash_in_a_job()  # no exception comes out

    assert calls == [1]  # the error logged while sending did not start a second alert


def test_the_live_settings_send_every_error_to_the_alert_handler() -> None:
    from configurations.settings import base

    handler = base.LOGGING["handlers"]["alert"]
    assert handler["class"] == "apps.platform.core.alerts.ErrorAlertHandler"
    assert handler["level"] == "ERROR"
    assert "alert" in base.LOGGING["root"]["handlers"]
    assert "alert" in base.LOGGING["loggers"]["django"]["handlers"]
