"""Build E77: the ML engineer's message of 27 Dec 2026.

1. The photo service's advice at the top of "Review a bag" (staff only; anything empty
   hidden; a pre-check is never "Authenticated").
2. The photos the service says are missing are pre-ticked under "Photos to take again".
3. The repairs she declared go to the originality job as ``listing_description``.
4. A price under 60% of the low end of our range waits for staff before buyers see it.
5. Jobs never wait longer than the server allows; a worker stopped for time is logged.
"""

from typing import Any

import pytest
from django.core import mail
from django.test import Client

from apps.intelligence.ml import services, staff_advice
from apps.intelligence.ml.models import MlRun
from apps.inventory.submissions import price_hold
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService
from apps.inventory.submissions.tests.test_going_live import accepted, agreement, list_it
from apps.inventory.submissions.tests.test_originality import (
    confirmed,
    originality,
    reviewer,
    status,
)
from apps.shop.listings.enums import ListingStatus
from apps.shop.pricing import services as pricing
from apps.shop.pricing.models import PriceRecommendation
from apps.users.accounts.tests.helpers import admin_login

pytestmark = pytest.mark.django_db
__all__ = ["agreement"]  # the fixture, used by name below

ADVICE = {
    "staff_advice": {
        "label": "needs_closer_look",
        "headline": "Heat stamp font looks a little thin; everything else matches.",
        "points_passed": 5,
        "points_judged": 6,
        "warnings": [{"what": "Heat stamp letters thinner than the reference"}],
        "passed": ["Stitch count per inch", "Turn-lock shape"],
        "still_needed": [{"slot": "serial", "what": "A sharp close-up of the serial sticker"}],
        "note": "Shadow mode: advice only.",
    },
    "risk": {"level": "medium"},
    "grade_advice": {"reason": "Light rubbing on two corners"},
}


def staff() -> Any:
    """The reviewer, made once per test however often asked for."""
    from apps.users.accounts.models import User

    return User.objects.filter(email="reviewer@samwab.com").first() or reviewer()


def review_page(client: Client, submission: SellSubmission) -> str:
    admin_login(client, staff())
    page = client.get(f"/admin/submissions/bagtoreview/{submission.pk}/review/")
    assert page.status_code == 200
    return page.content.decode()


# ---------- 1. the advice box ----------


def test_the_reader_keeps_what_is_there_and_drops_what_is_empty() -> None:
    found = staff_advice.read(ADVICE)
    assert found is not None
    assert found["label"] == "Needs a closer look"
    assert found["points"] == "5 of 6 points look right"
    assert found["warnings"] == ["Heat stamp letters thinner than the reference"]
    assert found["still_needed"] == ["A sharp close-up of the serial sticker"]
    assert (found["risk"], found["grade_reason"]) == ("medium", "Light rubbing on two corners")

    assert staff_advice.read({"score": 0.9}) is None  # an older answer
    assert staff_advice.read(None) is None
    judged_none = staff_advice.read({"staff_advice": {"points_passed": 0, "points_judged": 0}})
    assert judged_none is None
    only_label = staff_advice.read({"staff_advice": {"label": "Passed pre-check"}})
    assert only_label is not None and only_label["points"] == ""
    assert only_label["tone"] == "calm"


def test_staff_see_the_advice_at_the_top_of_the_review_page(
    client: Client, service: FakeService
) -> None:
    submission, run = confirmed(client)
    originality(client, run, score=0.6, decision="review", **ADVICE)

    assert "staff_advice" not in str(status(client, submission))  # never to her
    text = review_page(client, submission)
    assert text.index("Needs a closer look") < text.index("The bag")
    for line in (
        "5 of 6 points look right",
        "Heat stamp letters thinner than the reference",
        "Turn-lock shape",
        "A sharp close-up of the serial sticker",
        "Shadow mode: advice only.",
        "Risk: medium",
        "why: Light rubbing on two corners",
        "A pre-check isn't authentication",
    ):
        assert line in text, line
    assert "Authenticated" not in text.replace("authenticated only once", "")


def test_an_older_answer_shows_no_advice_box(client: Client, service: FakeService) -> None:
    submission, run = confirmed(client)
    originality(client, run, score=0.6, decision="review")
    text = review_page(client, submission)
    assert "samwab-advice-head" not in text
    assert "points look right" not in text


# ---------- 2. pre-ticked photos ----------


def test_the_missing_photos_are_pre_ticked(client: Client, service: FakeService) -> None:
    submission, run = confirmed(client)
    originality(client, run, score=0.6, decision="review", missing_slots=["front", "no_such"])
    text = review_page(client, submission)
    assert 'name="slots" value="front" checked' in text
    assert 'value="no_such"' not in text


# ---------- 3. her repairs to the originality job ----------


def test_her_declared_repairs_go_to_the_originality_job(
    client: Client, service: FakeService
) -> None:
    from apps.inventory.submissions import review

    submission, run = confirmed(client)
    assert "listing_description" not in run.request["context"]  # she declared none

    SellSubmission.objects.filter(pk=submission.pk).update(
        declared_repairs="  Handle re-glazed in 2024.  "
    )
    submission.refresh_from_db()
    again = review.start_originality(submission)
    assert again.request["context"]["listing_description"] == "Handle re-glazed in 2024."
    assert MlRun.objects.filter(step="originality").count() == 2


# ---------- 4. a very low price waits for staff ----------


def with_range(submission: SellSubmission, low: int) -> None:
    found = PriceRecommendation.objects.filter(submission=submission).order_by("-created_at")
    recommendation = found.first() or pricing.recommend(submission)
    pricing.staff_set(
        recommendation,
        low_minor=low,
        typical_minor=low + 100000,
        high_minor=low + 200000,
        by=staff(),
    )


def test_a_price_far_below_our_range_waits_for_staff(
    client: Client, service: FakeService, agreement: Any, django_capture_on_commit_callbacks: Any
) -> None:
    submission = accepted(client)
    with_range(submission, 1_400_000)  # 60% is 840,000
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        response = list_it(client, submission, ask_minor=780000, floor_minor=None)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["listing_held"] is True
    assert body["listing_held_message"] == price_hold.SELLER_MESSAGE
    assert "fake" not in response.content.decode().lower()
    submission.refresh_from_db()
    assert submission.listing is not None
    assert submission.listing.status == ListingStatus.DRAFT
    assert submission.price_hold_low_minor == 1_400_000
    mine = client.get(f"{SELL}").json()["results"]  # build E78: the desk's bags in progress
    assert [each["listing_held"] for each in mine if each["id"] == str(submission.pk)] == [True]
    assert not [m for m in mail.outbox if "live" in m.subject.lower()]

    member = staff()
    admin_login(client, member)
    queue = client.get("/admin/submissions/bagtoreview/").content.decode()
    assert "Listed: price far below our range" in queue
    url = f"/admin/submissions/bagtoreview/{submission.pk}/review/"
    page = client.get(url).content.decode()
    assert "Her price is far below our range" in page
    assert "$7,800.00" in page and "$14,000.00" in page

    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(url, {"release_price": "1"}).status_code == 302
    submission.refresh_from_db()
    assert submission.listing.status == ListingStatus.LIVE
    assert submission.price_released_by == member
    assert not price_hold.is_held(submission)
    again = client.post(url, {"release_price": "1"})
    assert "isn" in again.content.decode() and "waiting for a price check" in again.content.decode()


def test_a_price_at_sixty_percent_or_more_goes_live(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission = accepted(client)
    with_range(submission, 1_300_000)  # 60% is exactly 780,000
    response = list_it(client, submission, ask_minor=780000, floor_minor=None)
    assert response.status_code == 200, response.content
    assert response.json()["listing_held"] is False
    submission.refresh_from_db()
    assert submission.listing.status == ListingStatus.LIVE  # type: ignore[union-attr]
    assert submission.price_held_at is None


def test_with_no_range_nothing_is_held(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    assert price_hold.too_low(submission, 1) is None


# ---------- 5. jobs and the server's time limit ----------


def test_a_job_send_never_waits_past_the_server_limit() -> None:
    now = 100.0
    assert services.job_timeout(float("inf"), clock=lambda: now) == 90
    assert services.job_timeout(now + 20, clock=lambda: now) == 26  # stop time plus 6 s
    assert services.job_timeout(now + 1, clock=lambda: now) == 7
    assert services.job_timeout(now - 30, clock=lambda: now) == 1


def test_a_worker_stopped_for_time_is_logged_as_an_error(caplog: Any) -> None:
    from configurations.gunicorn_hooks import worker_timed_out

    class Worker:
        pid = 4242
        alive = True

    with caplog.at_level("ERROR"):
        worker_timed_out(Worker())
    assert any(
        record.levelname == "ERROR" and "past the server" in record.getMessage()
        for record in caplog.records
    )


def test_the_price_flag_has_staff_words() -> None:
    from apps.shop.pricing.admin import _FLAG_WORDS

    assert _FLAG_WORDS["ebay_condition_order"].startswith("eBay prices adjusted")


def test_the_status_says_not_held_before_listing(client: Client, service: FakeService) -> None:
    submission, _ = confirmed(client)
    body = client.get(f"{SELL}{submission.pk}/status/").json()
    assert (body["listing_held"], body["listing_held_message"]) == (False, None)
