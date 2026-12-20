"""The sell flow's step 6 (build E43): her checked bag goes live.

ML handoff "Going live": ``POST …/list/`` creates the Piece (consigned, with its
owner), copies the public slot photos as listing photos, and adds the listing's
consignment columns (asking and lowest price, fee, agreement acceptance); a
consigned piece still with its owner may be published. S14: one tick box each, then
the consignment agreement signed. S15: "Authenticated before it ships" (renamed in E53).
"""

from typing import Any

import pytest
from django.test import Client, override_settings

from apps.inventory.catalog.models import CaptureShot
from apps.inventory.pieces.enums import CustodyStatus, MediaKind, Source, VerificationStatus
from apps.inventory.pieces.models import Media
from apps.inventory.submissions import review
from apps.inventory.submissions.enums import SubmissionStatus
from apps.inventory.submissions.going_live import AGREEMENT_POINTS
from apps.inventory.submissions.models import SellSubmission
from apps.inventory.submissions.tests.helpers import SELL, FakeService
from apps.inventory.submissions.tests.test_originality import confirmed, reviewer
from apps.platform.audit.models import AuditEvent
from apps.shop.listings.enums import Fulfilment, ListingStatus
from apps.shop.listings.models import Listing
from apps.users.legal.enums import DocumentKind
from apps.users.legal.models import TermsAcceptance
from apps.users.legal.tests.helpers import publish

pytestmark = pytest.mark.django_db

ALL_POINTS = list(AGREEMENT_POINTS)


def accepted(client: Client, **fields: Any) -> SellSubmission:
    submission, _ = confirmed(client)
    SellSubmission.objects.filter(pk=submission.pk).update(**fields)
    submission.refresh_from_db()
    review.staff_decide(submission, decision="accept", by=reviewer(), grade="excellent")
    submission.refresh_from_db()
    return submission


def list_it(client: Client, submission: SellSubmission, key: str = "list-1", **body: Any) -> Any:
    sent = {
        "ask_minor": 780000,
        "floor_minor": 720000,
        "agreement_version": "1.0",
        "signed_name": "Ada Seller",
        "agreed": ALL_POINTS,
        **body,
    }
    return client.post(
        f"{SELL}{submission.pk}/list/",
        data=sent,
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=key,
    )


@pytest.fixture
def agreement() -> Any:
    return publish(DocumentKind.CONSIGNMENT_AGREEMENT, version="1.0")


def test_the_agreement_points(client: Client, service: FakeService) -> None:
    confirmed(client)  # signed in
    body = client.get("/api/v1/sell/agreement-points/").json()
    assert [point["code"] for point in body] == [
        "samwab_fee",
        "failed_sale_fee",
        "tag_and_fingerprint",
        "independent_couriers",
        "payout_timing",
    ]
    assert all(point["text"] for point in body)


def test_her_bag_goes_live(client: Client, service: FakeService, agreement: Any) -> None:
    submission = accepted(
        client, colour="Black", material="Caviar", production_year=2019, size_label="Medium"
    )
    CaptureShot.objects.filter(code="heat_stamp").update(is_public=False)  # like a serial code

    response = list_it(client, submission)

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "listed"
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.LISTED
    assert submission.listed_at is not None
    assert str(submission.listing_id) == body["listing_id"]

    piece = submission.piece
    assert piece is not None
    assert (piece.source, piece.custody_status) == (Source.CONSIGNED, CustodyStatus.WITH_OWNER)
    assert piece.current_owner == submission.seller
    assert piece.verification_status == VerificationStatus.UNVERIFIED
    assert piece.checked_with == ""
    assert (piece.title, piece.condition_grade) == ("Classic Flap, Black Caviar", "excellent")
    assert (piece.production_year, piece.size_label) == (2019, "Medium")
    assert piece.product_model == submission.confirmed_product_model
    assert piece.serial_or_date_code == ""  # her date code stays private to staff

    photos = list(Media.objects.filter(piece=piece).order_by("sort_order"))
    assert [(media.kind, media.label) for media in photos] == [(MediaKind.LISTING, "Front")]
    front = submission.photos.get(capture_shot__code="front", is_current=True)
    assert (photos[0].file.name, photos[0].sha256) == (front.file.name, front.sha256)

    listing = Listing.objects.get(piece=piece)
    assert listing.status == ListingStatus.LIVE and listing.published_at is not None
    assert (listing.fulfilment, listing.seller) == (Fulfilment.FROM_HOME, submission.seller)
    assert (listing.ask_minor, listing.floor_minor, listing.fee_bps) == (780000, 720000, 2500)
    assert listing.agreed_points == ALL_POINTS
    signed = listing.agreement_acceptance
    assert signed is not None
    assert (signed.user, signed.signed_name) == (submission.seller, "Ada Seller")
    assert signed.legal_document == agreement
    assert AuditEvent.objects.filter(object_id=str(submission.pk), action__endswith="listed")


def test_buyers_see_it_is_authenticated_before_it_ships(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission = accepted(client)
    list_it(client, submission)
    submission.refresh_from_db()
    client.logout()

    found = client.get(f"/api/v1/listings/{submission.listing_id}/")
    assert found.status_code == 200
    body = found.json()
    assert body["verification_label"] == "authenticated_before_it_ships"
    text = found.content.decode()
    assert "720000" not in text and "Ada Seller" not in text  # her floor and signature


def test_checkout_waits_for_seller_shipping(
    client: Client, service: FakeService, agreement: Any
) -> None:
    from apps.inventory.submissions.tests.helpers import seller as make_user
    from apps.shop.orders.exceptions import SellerShippingNotReadyError
    from apps.shop.orders.services import _check_buyable

    submission = accepted(client)
    list_it(client, submission)
    listing = Listing.objects.get()
    buyer = make_user("buyer@example.com")
    with pytest.raises(SellerShippingNotReadyError):
        _check_buyable(listing, buyer)
    with override_settings(SELLER_HELD_SALES_OPEN=True):
        _check_buyable(listing, buyer)


def test_the_floor_is_optional(client: Client, service: FakeService, agreement: Any) -> None:
    submission = accepted(client)
    assert list_it(client, submission, floor_minor=None).status_code == 200
    assert Listing.objects.get().floor_minor is None


def test_every_point_must_be_ticked(client: Client, service: FakeService, agreement: Any) -> None:
    submission = accepted(client)
    response = list_it(client, submission, agreed=["samwab_fee", "payout_timing", "nope"])
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "agreement_points_missing"
    assert [error["field"] for error in body["errors"]] == [
        "failed_sale_fee",
        "tag_and_fingerprint",
        "independent_couriers",
    ]
    assert not Listing.objects.exists()
    assert not TermsAcceptance.objects.exists()


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"floor_minor": 800000}, 422, "floor_above_ask"),
        ({"signed_name": " "}, 400, None),
        ({"agreement_version": "0.9"}, 409, "legal_document_not_current"),
        ({"ask_minor": 50}, 400, None),
    ],
)
def test_refusals(
    client: Client,
    service: FakeService,
    agreement: Any,
    body: dict[str, Any],
    status: int,
    code: str | None,
) -> None:
    submission = accepted(client)
    response = list_it(client, submission, **body)
    assert response.status_code == status, response.content
    if code:
        assert response.json()["code"] == code
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.ACCEPTED
    assert not Listing.objects.exists()


def test_no_agreement_in_force_means_no_listing(client: Client, service: FakeService) -> None:
    submission = accepted(client)
    response = list_it(client, submission)
    assert response.status_code == 409
    assert response.json()["code"] == "legal_document_not_current"


def test_only_an_accepted_bag_can_be_listed(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission, _ = confirmed(client)
    response = list_it(client, submission)
    assert response.status_code == 409
    assert response.json()["code"] == "not_ready_to_list"


def test_listing_twice_is_refused_but_a_retry_repeats_the_answer(
    client: Client, service: FakeService, agreement: Any
) -> None:
    submission = accepted(client)
    first = list_it(client, submission)
    again = list_it(client, submission)  # same Idempotency-Key: same answer
    assert again.status_code == 200 and again.json() == first.json()
    other = list_it(client, submission, key="list-2")
    assert other.status_code == 409
    assert other.json()["code"] == "not_ready_to_list"
    assert Listing.objects.count() == 1


def test_only_her_own_bag(client: Client, service: FakeService, agreement: Any) -> None:
    from apps.inventory.submissions.tests.helpers import seller as make_user

    submission = accepted(client)
    client.force_login(make_user("someone@example.com"))
    assert list_it(client, submission).status_code == 404


def test_staff_still_cant_list_consigned_pieces(
    client: Client, service: FakeService, agreement: Any
) -> None:
    from django.core.exceptions import ValidationError

    submission = accepted(client)
    list_it(client, submission)
    submission.refresh_from_db()
    piece = submission.piece
    Listing.objects.filter(piece=piece).update(status=ListingStatus.WITHDRAWN)
    staff_listing = Listing(piece=piece, fulfilment=Fulfilment.FROM_VAULT, ask_minor=100)
    with pytest.raises(ValidationError):
        staff_listing.full_clean(validate_constraints=False)


def test_with_payouts_required_she_lists_only_once_both_are_set_up(
    client: Client, service: FakeService, agreement: Any, settings: Any
) -> None:
    """Build E58: S13 before listing, when ``SELL_PAYOUTS_REQUIRED`` is on."""
    from apps.money.payments import payout_setup
    from apps.money.payments.models import PayoutSetup
    from apps.money.payments.providers import fake_provider

    settings.SELL_PAYOUTS_REQUIRED = True
    submission = accepted(client)

    refused = list_it(client, submission)

    assert refused.status_code == 409
    assert refused.json()["code"] == "payouts_not_set_up"
    submission.refresh_from_db()
    assert submission.status == SubmissionStatus.ACCEPTED

    stripe = fake_provider()
    payout_setup.payout_account_link(submission.seller, return_to="/sell")
    payout_setup.start_card(submission.seller)
    setup = PayoutSetup.objects.get(user=submission.seller)
    stripe.finish_payout_account(setup.stripe_account_id)
    stripe.finish_card_setup(setup.card_setup_id)

    listed = list_it(client, submission, key="list-2")
    assert listed.status_code == 200, listed.content


def test_without_the_switch_payouts_are_not_needed_yet(
    client: Client, service: FakeService, agreement: Any
) -> None:
    assert list_it(client, accepted(client)).status_code == 200


def test_with_id_required_she_lists_only_once_stripe_confirmed_it(
    client: Client, service: FakeService, agreement: Any, settings: Any
) -> None:
    """Build E59: S1.3 before listing, when ``SELL_IDENTITY_REQUIRED`` is on."""
    from apps.money.payments import identity_check
    from apps.money.payments.models import IdentityCheck
    from apps.money.payments.providers import fake_provider

    settings.SELL_IDENTITY_REQUIRED = True
    submission = accepted(client)

    refused = list_it(client, submission)

    assert refused.status_code == 409
    assert refused.json()["code"] == "identity_not_verified"

    identity_check.start(submission.seller, return_to="/sell")
    fake_provider().finish_identity_check(
        IdentityCheck.objects.get(user=submission.seller).stripe_session_id
    )
    assert list_it(client, submission, key="list-2").status_code == 200
