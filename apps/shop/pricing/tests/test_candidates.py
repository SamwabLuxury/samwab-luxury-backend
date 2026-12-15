"""Price candidates from the photo service (build E52; the ML team's guide, section 10).

Every Monday the ML team's price job finds recent sales of our designs and posts them
to ``POST /internal/comparable-candidates/``, signed like the webhooks. Each is kept
as a pending candidate; staff approve it in the admin before it becomes a past sale.
Asking prices (``kind: asking``) never become past sales. Only a malformed or
unsigned request is refused, because a refusal stops that week's run.
"""

import json
from datetime import date, timedelta
from typing import Any

import pytest
from django.test import Client

from apps.intelligence.ml.client import sign
from apps.inventory.catalog.models import Brand, Category, ComparableSale, ProductModel
from apps.inventory.catalog.tests.helpers import make_brand, make_category, make_product_model
from apps.platform.audit.models import AuditEvent
from apps.shop.pricing import candidates
from apps.shop.pricing.exceptions import CandidateNotApprovableError
from apps.shop.pricing.models import CandidateStatus, ComparableCandidate
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db

URL = "/internal/comparable-candidates/"
SECRET = "candidates-secret"  # noqa: S105 (a test value)


@pytest.fixture(autouse=True)
def _secret(settings: Any) -> None:
    settings.ML_WEBHOOK_SECRET = SECRET


@pytest.fixture
def design() -> ProductModel:
    chanel = make_brand("Chanel", slug="chanel")
    bags = Category.objects.filter(slug="bags").first() or make_category("Bags", slug="bags")
    return make_product_model("Classic Flap", brand=chanel, category=bags, slug="classic-flap")


def candidate(number: int = 1, **fields: Any) -> dict[str, Any]:
    found: dict[str, Any] = {
        "brand": "chanel",
        "product_model": "classic-flap",
        "category": "bags",
        "condition_grade": "excellent",
        "price_minor": 785000,
        "currency": "USD",
        "sold_on": (date.today() - timedelta(days=12)).isoformat(),
        "source": "marketplace",
        "source_url": f"https://example.test/sold/{number}",
        "source_listing_id": f"ebay_marketplace_insights:{number}",
        "accessories": ["dust_bag", "box"],
        "match_confidence": 0.93,
        "raw_title": "Chanel Classic Flap Medium Caviar",
        "kind": "sold",
        "agent_version": "price-agent-0.2.0",
    }
    found.update(fields)
    return found


def post(client: Client, body: Any, secret: str | None = SECRET) -> Any:
    raw = body if isinstance(body, bytes) else json.dumps(body, separators=(",", ":")).encode()
    headers = {"X-Samwab-Signature": sign(raw, secret)} if secret else {}
    return client.post(URL, data=raw, content_type="application/json", headers=headers)


# ---------- taking them in ----------


def test_a_signed_batch_is_stored_as_pending_candidates(
    client: Client, design: ProductModel
) -> None:
    response = post(client, {"candidates": [candidate(1), candidate(2, price_minor=812000)]})

    assert response.status_code == 200
    assert response.json() == {"stored": 2, "duplicates": 0, "skipped": 0}
    first = ComparableCandidate.objects.get(source_listing_id="ebay_marketplace_insights:1")
    assert first.status == CandidateStatus.PENDING
    assert (first.brand, first.product_model, first.category) == (
        design.brand,
        design,
        design.category,
    )
    assert (first.brand_slug, first.product_model_slug) == ("chanel", "classic-flap")
    assert first.price_minor == 785000
    assert first.condition_grade == "excellent"
    assert first.accessories == ["dust_bag", "box"]
    assert first.kind == "sold"
    assert first.raw_title == "Chanel Classic Flap Medium Caviar"
    # Nothing goes live by itself.
    assert not ComparableSale.objects.exists()


def test_an_unsigned_or_wrongly_signed_batch_is_refused(
    client: Client, design: ProductModel
) -> None:
    assert post(client, {"candidates": [candidate()]}, secret=None).status_code == 401
    assert post(client, {"candidates": [candidate()]}, secret="wrong").status_code == 401  # noqa: S106 (a test value)
    assert not ComparableCandidate.objects.exists()


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b'{"candidates": "x"}', b'{"other": []}', b'{"candidates": [1]}'],
)
def test_a_malformed_batch_is_refused(client: Client, body: bytes) -> None:
    response = post(client, body)
    assert response.status_code == 400
    assert response.json()["code"] == "candidates_not_understood"


def test_the_same_sale_next_week_is_a_duplicate_never_a_second_row(
    client: Client, design: ProductModel
) -> None:
    post(client, {"candidates": [candidate(1)]})
    response = post(client, {"candidates": [candidate(1), candidate(1, price_minor=790000)]})

    assert response.json() == {"stored": 0, "duplicates": 2, "skipped": 0}
    [kept] = ComparableCandidate.objects.all()
    # Still pending: the newest facts are kept.
    assert kept.price_minor == 790000
    assert kept.times_seen == 3


def test_a_decided_candidate_is_left_as_it_is(client: Client, design: ProductModel) -> None:
    post(client, {"candidates": [candidate(1)]})
    found = ComparableCandidate.objects.get()
    candidates.reject(found, by=editor())

    response = post(client, {"candidates": [candidate(1, price_minor=1)]})

    assert response.json()["duplicates"] == 1
    found.refresh_from_db()
    assert (found.status, found.price_minor) == (CandidateStatus.REJECTED, 785000)


def test_a_slug_we_do_not_know_is_kept_for_staff_to_place(
    client: Client, design: ProductModel
) -> None:
    response = post(
        client, {"candidates": [candidate(1, brand="goyard", product_model="saint-louis")]}
    )

    assert response.json()["stored"] == 1
    found = ComparableCandidate.objects.get()
    assert (found.brand, found.product_model) == (None, None)
    assert (found.brand_slug, found.product_model_slug) == ("goyard", "saint-louis")


def test_items_we_cannot_use_are_skipped_without_refusing_the_batch(
    client: Client, design: ProductModel
) -> None:
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    response = post(
        client,
        {
            "candidates": [
                candidate(1),
                candidate(2, price_minor=0),
                candidate(3, currency="EUR"),
                candidate(4, sold_on=tomorrow),
                candidate(5, kind="rumour"),
                candidate(6, source_listing_id=""),
                candidate(7, condition_grade="mint"),
            ]
        },
    )

    assert response.status_code == 200
    assert response.json() == {"stored": 1, "duplicates": 0, "skipped": 6}


def test_a_batch_has_at_most_500_candidates(client: Client) -> None:
    response = post(client, {"candidates": [candidate(n) for n in range(501)]})
    assert response.status_code == 400


def test_the_endpoint_is_not_in_the_api_description(client: Client) -> None:
    schema = client.get("/api/v1/schema/", headers={"Accept": "application/json"})
    assert "comparable-candidates" not in schema.content.decode()


# ---------- staff decide ----------


def editor() -> Any:
    from apps.users.accounts.models import User

    found = User.objects.filter(email="editor@samwab.com").first()
    return found or make_staff("editor@samwab.com", roles.CATALOG_EDITOR)


def test_approving_a_sold_candidate_makes_a_past_sale(client: Client, design: ProductModel) -> None:
    post(client, {"candidates": [candidate(1)]})
    found = ComparableCandidate.objects.get()
    by = editor()

    sale = candidates.approve(found, by=by)

    assert sale.source == "marketplace"
    assert (sale.brand, sale.product_model, sale.category) == (
        design.brand,
        design,
        design.category,
    )
    assert sale.condition_grade == "excellent"
    assert sale.price_minor == 785000
    assert sale.sold_on == found.sold_on
    assert sale.source_url == "https://example.test/sold/1"
    found.refresh_from_db()
    assert found.status == CandidateStatus.APPROVED
    assert found.comparable_sale == sale
    assert found.decided_by == by
    assert AuditEvent.objects.filter(action="pricing.comparablecandidate.approved").exists()


def test_an_asking_price_never_becomes_a_past_sale(client: Client, design: ProductModel) -> None:
    post(client, {"candidates": [candidate(1, kind="asking")]})
    found = ComparableCandidate.objects.get()

    with pytest.raises(CandidateNotApprovableError, match="asking price"):
        candidates.approve(found, by=editor())
    assert not ComparableSale.objects.exists()


def test_a_candidate_without_a_house_waits_for_staff_to_place_it(
    client: Client, design: ProductModel
) -> None:
    post(client, {"candidates": [candidate(1, brand="goyard", product_model="saint-louis")]})
    found = ComparableCandidate.objects.get()

    with pytest.raises(CandidateNotApprovableError, match="brand"):
        candidates.approve(found, by=editor())

    goyard: Brand = make_brand("Goyard", slug="goyard")
    found.brand = goyard
    found.category = design.category
    found.save()
    sale = candidates.approve(found, by=editor())
    assert (sale.brand, sale.product_model) == (goyard, None)


def test_a_candidate_is_decided_once(client: Client, design: ProductModel) -> None:
    post(client, {"candidates": [candidate(1)]})
    found = ComparableCandidate.objects.get()
    candidates.approve(found, by=editor())
    with pytest.raises(CandidateNotApprovableError, match="already"):
        candidates.approve(found, by=editor())
    with pytest.raises(CandidateNotApprovableError, match="already"):
        candidates.reject(found, by=editor())
    assert ComparableSale.objects.count() == 1


# ---------- the admin ----------


def test_a_catalog_editor_approves_and_rejects_from_the_queue(
    client: Client, design: ProductModel
) -> None:
    post(client, {"candidates": [candidate(1), candidate(2), candidate(3, kind="asking")]})
    admin_login(client, editor())
    queue = client.get("/admin/pricing/comparablecandidate/")
    assert queue.status_code == 200
    page = queue.content.decode()
    assert "Classic Flap" in page
    assert "$7,850.00" in page
    assert "Asking price" in page

    one, two, asking = (
        ComparableCandidate.objects.get(source_listing_id=f"ebay_marketplace_insights:{n}")
        for n in (1, 2, 3)
    )
    approve = client.post(
        "/admin/pricing/comparablecandidate/",
        {"action": "approve_selected", "_selected_action": [str(one.pk), str(asking.pk)]},
        follow=True,
    )
    assert approve.status_code == 200
    text = approve.content.decode()
    assert "1 approved as a past sale" in text
    assert "1 not approved" in text
    client.post(
        "/admin/pricing/comparablecandidate/",
        {"action": "reject_selected", "_selected_action": [str(two.pk)]},
    )
    statuses = dict(ComparableCandidate.objects.values_list("source_listing_id", "status"))
    assert statuses == {
        "ebay_marketplace_insights:1": "approved",
        "ebay_marketplace_insights:2": "rejected",
        "ebay_marketplace_insights:3": "pending",
    }
    assert ComparableSale.objects.count() == 1


def test_intake_staff_cannot_see_the_queue(client: Client) -> None:
    admin_login(client, make_staff("intake@samwab.com", roles.INTAKE_STAFF))
    assert client.get("/admin/pricing/comparablecandidate/").status_code == 403
