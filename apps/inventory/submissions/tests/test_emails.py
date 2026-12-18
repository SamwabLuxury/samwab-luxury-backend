"""Sell-flow emails (build E45): the seller hears at each step; reviewers hear when a
bag waits. Sent after the commit, once per kind and key, retried after an outage."""

from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.test import Client
from django.utils import timezone

from apps.inventory.submissions import emails, review
from apps.inventory.submissions.models import SellEmail
from apps.inventory.submissions.tests.helpers import FakeService
from apps.inventory.submissions.tests.test_originality import confirmed, originality
from apps.shop.pricing import services as pricing
from apps.shop.pricing.models import PriceRecommendation
from apps.shop.pricing.tests.test_pricing import sales, staff
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import make_staff

pytestmark = pytest.mark.django_db


@pytest.fixture
def commit(django_capture_on_commit_callbacks: Any) -> Any:
    return django_capture_on_commit_callbacks


def bodies(message: Any) -> str:
    return str(message.body) + str(message.alternatives[0].content)


def test_accepted_with_a_price_range(client: Client, service: FakeService, commit: Any) -> None:
    submission, _ = confirmed(client)
    sales(*[(7000, "excellent")] * 3)
    mail.outbox.clear()
    with commit(execute=True):
        review.staff_decide(submission, decision="accept", by=staff(), grade="excellent")

    [message] = mail.outbox
    assert message.to == ["seller@example.com"]
    assert message.subject == "Your Chanel Classic Flap passed our check"
    text = bodies(message)
    assert "passed our pre-check" in text
    assert "$7,000.00" in text and "Set your price" in text
    # Build E55: the price page's own sentence (here past sales), never a fixed one.
    assert "Based on 3 sales of the Chanel Classic Flap in Excellent condition" in text
    assert "http://localhost:3000/sell" in text or "/sell" in text
    for secret in ("score", "0.9", "evidence", "auction.example"):
        assert secret not in text
    row = SellEmail.objects.get()
    assert (row.kind, row.sent_to, row.attempts) == ("accepted", ["seller@example.com"], 1)
    assert row.sent_at is not None


def test_specialist_price_then_price_ready(
    client: Client, service: FakeService, commit: Any
) -> None:
    submission, _ = confirmed(client)
    with commit(execute=True):
        review.staff_decide(submission, decision="accept", by=staff(), grade="excellent")
    assert "A pricing specialist will set your range" in bodies(mail.outbox[-1])
    mail.outbox.clear()

    found = PriceRecommendation.objects.get()
    with commit(execute=True):
        pricing.staff_set(
            found, low_minor=500000, typical_minor=550000, high_minor=600000, by=staff()
        )
    [message] = mail.outbox
    assert message.subject == "Your price range is ready"
    assert "$5,500.00" in bodies(message)

    mail.outbox.clear()
    with commit(execute=True):  # a later change of a range she already has: no email
        pricing.staff_set(
            found, low_minor=510000, typical_minor=550000, high_minor=600000, by=staff()
        )
    assert mail.outbox == []


def test_more_photos(client: Client, service: FakeService, commit: Any) -> None:
    submission, _ = confirmed(client)
    with commit(execute=True):
        review.staff_decide(submission, decision="unsure", by=staff(), slots_wanted=["heat_stamp"])
    [message] = mail.outbox
    assert message.subject == "We need another photo of your bag"
    assert "heat stamp close-up" in bodies(message)


def test_declined(client: Client, service: FakeService, commit: Any) -> None:
    other, _ = confirmed(client)
    mail.outbox.clear()
    with commit(execute=True):
        review.staff_decide(other, decision="decline", by=staff(), note="Stitching wrong")
    [declined] = mail.outbox
    assert declined.subject == "The result of our check on your bag"
    assert "We can't accept this bag." in bodies(declined)
    assert "Stitching wrong" not in bodies(declined)


def test_reviewers_hear_when_a_bag_waits(client: Client, service: FakeService, commit: Any) -> None:
    make_staff("reviewer-two@samwab.com", roles.REVIEWER)
    make_staff("intake@samwab.com", roles.INTAKE_STAFF)
    staff()  # reviewer@samwab.com
    submission, run = confirmed(client)
    mail.outbox.clear()
    with commit(execute=True):
        originality(client, run, score=0.6, decision="review")

    [message] = mail.outbox
    # Python's order, the same on every database: "-" sorts before "@".
    assert message.to == ["reviewer-two@samwab.com", "reviewer@samwab.com"]
    assert emails.reviewers() == sorted(emails.reviewers())
    assert message.subject == "Bag to review: Chanel Classic Flap"
    assert (
        f"https://api.samwabluxury.com/admin/submissions/bagtoreview/{submission.pk}/review/"
        in bodies(message)
    )
    assert "seller@example.com" in bodies(message)


def test_listed(client: Client, service: FakeService, commit: Any) -> None:
    from apps.inventory.submissions.tests.test_going_live import accepted, list_it
    from apps.users.legal.enums import DocumentKind
    from apps.users.legal.tests.helpers import publish

    publish(DocumentKind.CONSIGNMENT_AGREEMENT, version="1.0")
    submission = accepted(client)
    mail.outbox.clear()
    with commit(execute=True):
        assert list_it(client, submission).status_code == 200
    [message] = mail.outbox
    assert message.subject == "Your bag is live on Samwab"
    text = bodies(message)
    assert "$7,800.00" in text and "$5,850.00" in text  # 25% fee taken
    submission.refresh_from_db()
    assert f"/piece/{submission.listing_id}" in text


def test_once_per_kind_and_key(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    emails.queue(submission, "declined", "a")
    emails.queue(submission, "declined", "a")
    emails.queue(submission, "declined", "b")
    assert SellEmail.objects.count() == 2


def test_an_outage_is_retried_by_the_job(
    client: Client, service: FakeService, commit: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    submission, _ = confirmed(client)

    def down(message: Any) -> None:
        raise OSError("mail is down")

    monkeypatch.setattr(emails, "deliver", down)
    with commit(execute=True):
        review.staff_decide(submission, decision="decline", by=staff())
    row = SellEmail.objects.get()
    assert (row.sent_at, row.attempts, row.last_error) == (None, 1, "mail is down")

    later = time.monotonic() + 30
    assert emails.send_waiting_sell_emails(later) == {"sent": 0, "failed": 0, "left": 0}
    SellEmail.objects.update(created_at=timezone.now() - timedelta(minutes=2))
    monkeypatch.setattr(emails, "deliver", lambda message: message.send())
    mail.outbox.clear()
    assert emails.send_waiting_sell_emails(later) == {"sent": 1, "failed": 0, "left": 0}
    assert len(mail.outbox) == 1
    row.refresh_from_db()
    assert (row.attempts, row.last_error) == (2, "")


def test_gives_up_after_five_tries(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    emails.queue(submission, "declined", "x")
    SellEmail.objects.update(attempts=SellEmail.MAX_ATTEMPTS)
    assert emails.send(SellEmail.objects.get().pk) is False


def test_nobody_to_tell(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    # no reviewers exist
    emails.queue(submission, "review_waiting", "k")
    row = SellEmail.objects.get()
    assert emails.send(row.pk) is False
    row.refresh_from_db()
    assert row.sent_at is not None and row.last_error == "nobody to send to"


def test_the_job_is_registered() -> None:
    from apps.platform.core import jobs

    assert "send_waiting_sell_emails" in [job.name for job in jobs.registered()]
