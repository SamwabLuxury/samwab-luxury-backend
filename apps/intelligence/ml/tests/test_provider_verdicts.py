"""Build E53: LegitApp and Entrupy verdicts on sold sell-flow bags go back to the photo
service as outcomes (the ML guide, section 7), so it can tune its risk filter.

Staff record the verdict on the piece ("Verified authentic" or "Not authentic"); the
piece's "checked with" names the service and its reference.
"""

from typing import Any

import pytest
from django.test import Client

from apps.intelligence.ml.models import MlOutcome
from apps.inventory.passports import services as passports
from apps.inventory.pieces.models import Piece
from apps.inventory.submissions import review
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import FakeService
from apps.inventory.submissions.tests.test_going_live import agreement, list_it
from apps.inventory.submissions.tests.test_originality import confirmed, originality
from apps.shop.listings.tests.helpers import make_live_listing
from apps.shop.pricing.tests.test_pricing import staff

pytestmark = pytest.mark.django_db

__all__ = ["agreement"]  # the fixture, used by name


def listed_piece(client: Client, checked_with: str, reference: str = "LA-55K1") -> Piece:
    """A seller's bag: checked by the model, accepted by staff, listed by her."""
    submission, run = confirmed(client)
    originality(client, run)  # shadow mode: waits for staff
    review.staff_decide(submission, decision="accept", by=staff(), grade="excellent")
    assert list_it(client, submission).status_code == 200
    submission.refresh_from_db()
    piece = submission.piece
    assert piece is not None
    Piece.objects.filter(pk=piece.pk).update(checked_with=checked_with, check_reference=reference)
    piece.refresh_from_db()
    MlOutcome.objects.all().delete()  # the staff decision's own outcome is not under test
    return piece


@pytest.mark.parametrize(
    ("checked_with", "source"), [("LegitApp", "legitapp"), ("Entrupy", "entrupy")]
)
def test_an_authentic_verdict_is_sent_with_its_reference(
    client: Client, service: FakeService, agreement: Any, checked_with: str, source: str
) -> None:
    piece = listed_piece(client, checked_with)

    passports.verify(piece, by=staff())

    [outcome] = MlOutcome.objects.all()
    submission = SellSubmission.objects.get(piece=piece)
    assert outcome.run.submission_id == submission.pk
    assert outcome.as_payload() == {
        "run_id": str(outcome.run_id),
        "step": "originality",
        "source": source,
        "submission_id": str(submission.pk),
        "brand": "chanel",
        "model": "classic-flap-medium",
        "authenticity": "authentic",
        "note": f"{checked_with} LA-55K1",
    }


def test_a_failed_bag_is_sent_as_not_authentic(
    client: Client, service: FakeService, agreement: Any
) -> None:
    piece = listed_piece(client, "LegitApp")

    passports.mark_not_authentic(piece, by=staff())

    [outcome] = MlOutcome.objects.all()
    assert (outcome.source, outcome.authenticity) == ("legitapp", "not_authentic")


def test_a_samwab_only_check_sends_nothing(
    client: Client, service: FakeService, agreement: Any
) -> None:
    piece = listed_piece(client, "")

    passports.verify(piece, by=staff())

    assert not MlOutcome.objects.exists()


def test_house_pieces_send_nothing() -> None:
    listing = make_live_listing()
    piece = listing.piece
    Piece.objects.filter(pk=piece.pk).update(
        checked_with="LegitApp", verification_status="unverified"
    )
    piece.refresh_from_db()

    passports.mark_not_authentic(piece, by=staff())

    assert not MlOutcome.objects.exists()
