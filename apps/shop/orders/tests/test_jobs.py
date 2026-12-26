"""The shop's jobs that run every 5 minutes (build E30).

Before E30 these ran only by hand: a piece held at checkout was freed only when the
next buyer came, a missed Stripe notice left a paid order "waiting", and a
confirmation email a mail outage held back was never retried.
"""

import time
from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.test import Client, override_settings
from django.utils import timezone

from apps.money.payments.providers import fake_provider
from apps.platform.core import jobs
from apps.platform.idempotency.models import IdempotencyKey
from apps.shop.orders import emails, services
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import buyer, live_listing, place_order, stripe_says
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db

SECRET = "jobs-secret-for-the-tests-0123456789"  # noqa: S105 (made up)
RUN = f"/api/v1/jobs/run/{SECRET}/"
PAST = 0.0  # a stopping time already gone


@pytest.fixture
def commits(django_capture_on_commit_callbacks: Any) -> Any:
    """Run "after the payment is saved" callbacks, as a real request would."""
    return django_capture_on_commit_callbacks


def expire_hold(order: Order) -> None:
    Order.objects.filter(pk=order.pk).update(hold_until=timezone.now() - timedelta(seconds=1))


def resend_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(message: Any) -> None:
        raise ConnectionError("Resend is down")

    monkeypatch.setattr("apps.shop.orders.emails.deliver", broken)


def test_the_jobs_are_registered_in_a_sensible_order() -> None:
    """Payments are checked before holds expire, so a buyer who paid in the last
    minutes is never cancelled; emails go after both. The platform's key clean-up
    registers first (Django starts the platform apps first); its place does not matter."""
    names = [job.name for job in jobs.registered()]

    assert names == [
        "delete_old_request_keys",
        "check_waiting_refunds",  # build E33 (payments starts before orders)
        "check_waiting_payments",
        "free_expired_holds",
        "send_waiting_confirmations",
        "send_waiting_shipped_emails",  # build E31
        "send_waiting_refund_emails",  # build E33
        "complete_after_return_window",  # build E34
        "send_waiting_return_emails",  # build E34
        "refund_unsent_seller_sales",  # build E75 (a seller's bag not sent in time)
        "send_waiting_seller_emails",  # build E75
        "send_waiting_sell_emails",  # build E45 (sell-flow emails)
        "resend_stuck_ml_runs",  # build E38 (the photo service)
        "send_ml_outcomes",  # build E51 (what turned out true, back to the photo service)
        "settle_late_prices",  # build E53 (past-sales ranges when the price job is late)
        "expire_offers",  # build E44 (offers)
        "lapse_unpaid_reservations",  # build E44
    ]


@override_settings(JOBS_SECRET=SECRET)
def test_one_call_does_them_all(
    client: Client, commits: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale, _ = place_order(buyer("ada@example.com"), live_listing())
    expire_hold(stale)
    missed, _ = place_order(buyer("bea@example.com"), live_listing())
    fake_provider().set_status(missed.payments.get().provider_payment_id, "succeeded")
    with monkeypatch.context() as patch:
        resend_is_down(patch)
        with commits(execute=True):
            unsent, _ = place_order(buyer("cy@example.com"), live_listing())
            stripe_says(unsent, "succeeded")
    IdempotencyKey.objects.create(
        user=make_user("dee@example.com"),
        key="old",
        endpoint="POST /api/v1/orders/",
        request_sha256="0" * 64,
        expires_at=timezone.now() - timedelta(minutes=1),
    )

    response = client.get(RUN)  # inside the test's transaction: no commit hooks run

    assert response.status_code == 200
    assert response.json() == {
        "jobs": [
            {"job": "delete_old_request_keys", "status": "done", "counts": {"deleted": 1}},
            {"job": "check_waiting_refunds", "status": "done", "counts": {"checked": 0, "left": 0}},
            {"job": "check_waiting_payments", "status": "done", "counts": {"checked": 2}},
            {"job": "free_expired_holds", "status": "done", "counts": {"freed": 1, "left": 0}},
            {
                "job": "send_waiting_confirmations",
                "status": "done",
                # the outage's email, and the missed webhook's order just marked paid
                "counts": {"sent": 2, "left": 0},
            },
            {
                "job": "send_waiting_shipped_emails",
                "status": "done",
                "counts": {"sent": 0, "left": 0},
            },
            {
                "job": "send_waiting_refund_emails",
                "status": "done",
                "counts": {"sent": 0, "left": 0},
            },
            {
                "job": "complete_after_return_window",
                "status": "done",
                "counts": {"completed": 0, "left": 0},
            },
            {
                "job": "send_waiting_return_emails",
                "status": "done",
                "counts": {"sent": 0, "left": 0},
            },
            {
                "job": "refund_unsent_seller_sales",
                "status": "done",
                "counts": {"refunded": 0, "failed": 0, "left": 0},
            },
            {
                "job": "send_waiting_seller_emails",
                "status": "done",
                "counts": {"sold": 0, "reminded": 0, "left": 0},
            },
            {
                "job": "send_waiting_sell_emails",
                "status": "done",
                "counts": {"sent": 0, "failed": 0, "left": 0},
            },
            {
                "job": "resend_stuck_ml_runs",
                "status": "done",
                "counts": {"not_configured": 1},
            },
            {
                "job": "send_ml_outcomes",
                "status": "done",
                "counts": {"not_configured": 1},
            },
            {"job": "settle_late_prices", "status": "done", "counts": {"settled": 0, "left": 0}},
            {"job": "expire_offers", "status": "done", "counts": {"expired": 0, "left": 0}},
            {
                "job": "lapse_unpaid_reservations",
                "status": "done",
                "counts": {"lapsed": 0, "left": 0},
            },
        ]
    }
    stale.refresh_from_db()
    missed.refresh_from_db()
    assert (stale.status, missed.status) == ("cancelled", "paid")
    assert sorted(m.to[0] for m in mail.outbox) == ["bea@example.com", "cy@example.com"]
    assert not IdempotencyKey.objects.filter(key="old").exists()


@override_settings(JOBS_SECRET=SECRET)
def test_nothing_to_do_reports_zeros(client: Client) -> None:
    counts = [row["counts"] for row in client.get(RUN).json()["jobs"]]

    assert counts == [
        {"deleted": 0},
        {"checked": 0, "left": 0},
        {"checked": 0},
        {"freed": 0, "left": 0},
        {"sent": 0, "left": 0},
        {"sent": 0, "left": 0},
        {"sent": 0, "left": 0},
        {"completed": 0, "left": 0},
        {"sent": 0, "left": 0},
        {"refunded": 0, "failed": 0, "left": 0},  # a seller's bag not sent (E75)
        {"sold": 0, "reminded": 0, "left": 0},  # seller emails (E75)
        {"sent": 0, "failed": 0, "left": 0},  # sell-flow emails (E45)
        {"not_configured": 1},  # no photo service set in tests
        {"not_configured": 1},  # outcomes: likewise
        {"settled": 0, "left": 0},  # late price jobs (E53)
        {"expired": 0, "left": 0},  # offers (E44)
        {"lapsed": 0, "left": 0},
    ]


@override_settings(JOBS_SECRET=SECRET)
def test_running_twice_does_the_work_once(client: Client) -> None:
    stale, _ = place_order()
    expire_hold(stale)

    client.get(RUN)
    second = client.get(RUN).json()["jobs"][3]

    assert second["counts"] == {"freed": 0, "left": 0}


@override_settings(JOBS_SECRET=SECRET)
def test_a_paid_order_past_its_hold_is_marked_paid_not_cancelled(client: Client) -> None:
    order, _ = place_order()
    expire_hold(order)
    fake_provider().set_status(order.payments.get().provider_payment_id, "succeeded")

    client.get(RUN)

    order.refresh_from_db()
    assert order.status == "paid"


# ---------- Each job stops when its time is up ----------


def test_freeing_holds_stops_at_the_stopping_time() -> None:
    stale, _ = place_order()
    expire_hold(stale)

    assert services.expire_stale_orders(until=PAST) == 0
    stale.refresh_from_db()
    assert stale.status == "pending_payment"  # left for the next run
    assert services.expire_stale_orders(until=time.monotonic() + 60) == 1


def test_checking_payments_stops_at_the_stopping_time() -> None:
    order, _ = place_order()
    fake_provider().set_status(order.payments.get().provider_payment_id, "succeeded")

    assert services.reconcile_pending(until=PAST) == 0
    order.refresh_from_db()
    assert order.status == "pending_payment"


def test_sending_emails_stops_at_the_stopping_time(
    commits: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        resend_is_down(patch)
        with commits(execute=True):
            order, _ = place_order()
            stripe_says(order, "succeeded")

    assert emails.send_waiting(until=PAST) == (0, 1)
    assert emails.send_waiting(until=time.monotonic() + 60) == (1, 0)


def test_the_job_reports_what_was_left_for_next_time() -> None:
    stale, _ = place_order()
    expire_hold(stale)
    [free] = [job for job in jobs.registered() if job.name == "free_expired_holds"]

    assert free.run(PAST) == {"freed": 0, "left": 1}


def test_without_a_stopping_time_everything_is_done() -> None:
    """The commands (run by hand) still do all the work, as before."""
    first, _ = place_order(buyer("ada@example.com"), live_listing())
    second, _ = place_order(buyer("bea@example.com"), live_listing())
    expire_hold(first)
    expire_hold(second)

    assert services.expire_stale_orders() == 2
