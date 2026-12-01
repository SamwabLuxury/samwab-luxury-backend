"""The admin, finished and in colour (build E23).

Statuses show as coloured badges, lists show photos, a piece opens with an "at a
glance" panel, orders are grouped, the audit log reads in words, the home page shows
each role what needs attention, and the account page is a plain roles checklist.
"""

import re
from typing import Any

import pytest
from django.test import Client

from apps.inventory.passports.tests.helpers import a_piece, verified
from apps.platform.core.admin_badges import GOOD, STOPPED, WAITING, badge, thumbnail
from apps.shop.listings import services as listing_services
from apps.shop.listings.tests.helpers import make_admin, make_live_listing, ready_piece
from apps.shop.orders.tests.helpers import address_of, buyer, place_order, stripe_says
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import admin_login, make_staff
from apps.users.addresses.tests.helpers import make_user

pytestmark = pytest.mark.django_db

GREEN, AMBER, RED = "bg-green-100", "bg-orange-100", "bg-red-100"


@pytest.fixture
def boss(client: Client) -> Client:
    admin_login(client, make_admin())
    return client


def page(client: Client, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    return response.content.decode()


def badged(text: str, word: str, colour: str) -> bool:
    """Whether ``word`` appears inside a badge of ``colour``."""
    pattern = r'<span class="[^"]*' + colour + r'[^"]*"[^>]*>\s*' + re.escape(word) + r"\s*</span>"
    return re.search(pattern, text) is not None


# ---------- the badge itself ----------


def test_a_badge_is_unfolds_coloured_label() -> None:
    assert GREEN in badge("Live", GOOD)
    assert AMBER in badge("Draft", WAITING)
    assert RED in badge("Withdrawn", STOPPED)
    assert "Live" in badge("Live", GOOD)


def test_a_thumbnail_or_an_empty_square() -> None:
    assert 'src="https://x/y.jpg"' in thumbnail("https://x/y.jpg", "Kelly")
    assert "samwab-thumb-empty" in thumbnail(None, "Kelly")


# ---------- coloured lists ----------


def test_the_piece_list_shows_photos_and_coloured_statuses(boss: Client) -> None:
    piece = ready_piece(title="Kelly 28, Gold Togo")
    verified(piece)
    a_piece(title="Plain piece, no photo")

    text = page(boss, "/admin/pieces/piece/")

    assert 'class="samwab-thumb"' in text
    assert "samwab-thumb-empty" in text
    assert badged(text, "Verified", GREEN)
    assert badged(text, "Unverified", AMBER)


def test_the_piece_list_costs_the_same_queries_with_more_pieces(
    boss: Client, django_assert_max_num_queries: Any
) -> None:
    for _ in range(4):
        ready_piece()

    with django_assert_max_num_queries(14):
        boss.get("/admin/pieces/piece/")


def test_the_listing_list_shows_photos_and_coloured_statuses(boss: Client) -> None:
    live = make_live_listing()
    withdrawn = make_live_listing()
    listing_services.withdraw_listing(withdrawn, by=make_admin())

    text = page(boss, "/admin/listings/listing/")

    assert str(live.piece) in text
    assert 'class="samwab-thumb"' in text
    assert badged(text, "Live", GREEN)
    assert badged(text, "Withdrawn", RED)


def test_the_order_list_colours_paid_and_waiting(boss: Client) -> None:
    ada = buyer()
    paid, _ = place_order(ada, shipping_address=address_of(ada))
    stripe_says(paid, "succeeded")
    place_order(ada, shipping_address=address_of(ada))

    text = page(boss, "/admin/orders/order/")

    assert badged(text, "Paid", GREEN)
    assert badged(text, "Waiting for payment", AMBER)


@pytest.mark.parametrize(
    ("path", "word"),
    [
        ("/admin/legal/legaldocument/", "Draft"),
        ("/admin/listings/drop/", "Upcoming"),
        ("/admin/catalog/captureprotocol/", "Draft"),
    ],
)
def test_other_lists_have_badges(boss: Client, path: str, word: str) -> None:
    from apps.inventory.catalog.models import CaptureProtocol
    from apps.inventory.catalog.services import add_protocol
    from apps.inventory.catalog.tests.helpers import make_category
    from apps.shop.listings.tests.test_drops import make_drop

    make_drop("upcoming", number=9, name="Winter")
    add_protocol(CaptureProtocol(category=make_category("Totes")), by=make_admin())

    text = page(boss, path)

    assert badged(text, word, AMBER) or badged(text, word, "bg-blue-100")


def test_the_mailing_list_colours_members(boss: Client) -> None:
    from django.utils import timezone

    from apps.users.mailing_list.models import ListMember

    ListMember.objects.create(
        email="bea@example.com", status="confirmed", confirmed_at=timezone.now()
    )

    assert badged(page(boss, "/admin/mailing_list/listmember/"), "On the list", GREEN)


# ---------- the piece page ----------


def test_a_piece_opens_with_an_at_a_glance_panel(boss: Client) -> None:
    listing = make_live_listing()
    passport = verified(listing.piece)

    text = page(boss, f"/admin/pieces/piece/{listing.piece.pk}/change/")

    assert "At a glance" in text
    assert 'class="samwab-thumb"' in text
    assert f"/api/v1/passports/{passport.public_code}/" in text
    assert f"/admin/listings/listing/{listing.pk}/change/" in text
    assert badged(text, "Verified", GREEN)


def test_a_new_piece_has_no_panel_yet(boss: Client) -> None:
    assert "At a glance" not in page(boss, "/admin/pieces/piece/add/")


def test_plain_labels_on_the_piece_page(boss: Client) -> None:
    text = page(boss, f"/admin/pieces/piece/{a_piece().pk}/change/")

    assert "HS code (customs)" in text
    assert "Hs code" not in text


# ---------- the order page ----------


def test_the_order_page_is_grouped(boss: Client) -> None:
    ada = buyer()
    order, _ = place_order(ada, shipping_address=address_of(ada))

    text = page(boss, f"/admin/orders/order/{order.pk}/change/")

    for heading in ("The order", "Buyer and delivery", "Money", "Dates", "Technical"):
        assert heading in text
    # Build E27: the pieces are listed under the order, each with its price.
    assert "Kelly 28, Gold Togo" in text
    assert "Paid with" in text
    assert "Commission bps" not in text


# ---------- the audit log ----------


def test_the_audit_log_reads_in_words_with_a_link(boss: Client) -> None:
    piece = a_piece(title="Kelly 28, Gold Togo")
    verified(piece)

    text = page(boss, "/admin/audit/auditevent/")

    assert "Piece: check result recorded" in text
    assert "Passport: issued" in text
    assert f"/admin/pieces/piece/{piece.pk}/change/" in text
    assert "pieces.piece.verification_set" not in text


def test_an_audit_row_for_a_deleted_item_still_shows(boss: Client) -> None:
    from apps.platform.audit.models import AuditEvent

    AuditEvent.objects.create(
        action="catalog.material.deleted",
        object_type="catalog.material",
        object_id="00000000-0000-0000-0000-000000000000",
    )

    assert "Material: deleted" in page(boss, "/admin/audit/auditevent/")


# ---------- the home page ----------


def test_a_reviewer_sees_pieces_waiting_for_a_check(client: Client) -> None:
    a_piece()
    a_piece()
    admin_login(client, make_staff("rev@samwab.com", roles.REVIEWER))

    text = page(client, "/admin/")

    assert "Needs attention" in text
    assert "Pieces waiting for a check" in text
    assert "verification_status__exact=unverified" in text
    assert "no tasks yet" not in text


def test_finance_sees_orders_waiting_for_payment(client: Client) -> None:
    ada = buyer()
    place_order(ada, shipping_address=address_of(ada))
    admin_login(client, make_staff("fin@samwab.com", roles.FINANCE))

    text = page(client, "/admin/")

    assert "Orders waiting for payment" in text
    assert "Pieces waiting for a check" not in text


def test_a_superuser_is_told_about_placeholder_legal_texts(boss: Client) -> None:
    assert "Legal texts still on placeholder" in page(boss, "/admin/")


def test_nothing_waiting_says_all_clear(client: Client) -> None:
    admin_login(client, make_staff("cat@samwab.com", roles.CATALOG_EDITOR))

    assert "All clear" in page(client, "/admin/")


# ---------- the account page ----------


def test_the_account_page_is_a_plain_roles_checklist(boss: Client) -> None:
    ada = make_user("ada@example.com")

    text = page(boss, f"/admin/accounts/user/{ada.pk}/change/")

    assert "Intake staff: books pieces in" in text
    assert "User permissions" not in text
    assert "algorithm" not in text  # no password hash


def test_ticking_a_role_gives_it(boss: Client) -> None:
    ada = make_user("ada@example.com")
    form = boss.get(f"/admin/accounts/user/{ada.pk}/change/").context["adminform"].form
    data = {k: v for k, v in form.initial.items() if v is not None and k != "password"}
    data.update({"email": ada.email, "locale": "en", "timezone": "UTC", "verification_tier": 0})
    from django.contrib.auth.models import Group

    reviewer = Group.objects.get(name=roles.REVIEWER)
    data["groups"] = [str(reviewer.pk)]
    data.pop("user_permissions", None)

    response = boss.post(f"/admin/accounts/user/{ada.pk}/change/", data)

    assert response.status_code == 302, response.content.decode()[:3000]
    ada.refresh_from_db()
    assert list(ada.groups.values_list("name", flat=True)) == [roles.REVIEWER]


# ---------- small gaps ----------


def test_the_flaws_box_is_styled(client: Client) -> None:
    admin_login(client, make_staff("in@samwab.com", roles.INTAKE_STAFF))

    text = page(client, "/admin/passports/conditionreport/add/")

    assert 'name="flaw_lines"' in text
    box = re.search(r'<textarea[^>]*name="flaw_lines"[^>]*>', text)
    assert box is not None and "border" in box.group(0)


def test_the_passport_page_links_to_the_public_page(boss: Client) -> None:
    passport = verified(a_piece())

    text = page(boss, f"/admin/passports/passport/{passport.pk}/change/")

    assert f"/api/v1/passports/{passport.public_code}/" in text


def test_a_piece_with_nothing_yet_says_so(boss: Client) -> None:
    text = page(boss, f"/admin/pieces/piece/{a_piece(condition_grade='excellent').pk}/change/")

    assert "No passport or listing yet." in text
    assert "Grade: Excellent" in text


def test_an_action_from_a_removed_model_still_reads() -> None:
    from apps.platform.audit.words import describe

    assert describe("old_app.thing.created") == "Thing: added"
    assert describe("pieces.piece.custody_moved") == "Piece: moved"
