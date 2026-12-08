"""Build A2 (admin-design-plan.md): the admin tidy-up.

- The piece, listing and order lists lead with the passport number, and their search
  boxes find a passport however it is typed.
- A read-only Refunds list for support and finance.
- The menu grouped by job; a serif page title on every page but home.
"""

from typing import Any

import pytest
from django.core import mail
from django.test import Client

from apps.inventory.passports.models import Passport
from apps.inventory.passports.tests.helpers import a_piece, verified
from apps.inventory.pieces.models import Piece
from apps.platform.core.admin_passport import passport_cell, printed, typed_number
from apps.shop.listings.tests.helpers import make_admin
from apps.shop.orders import refunds
from apps.shop.orders.models import Order
from apps.shop.orders.tests.helpers import buyer, live_listing, place_order, stripe_says
from apps.users.accounts import roles
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _site(settings: Any) -> None:
    settings.FRONTEND_URL = "https://samwabluxury.com"
    settings.MY_VAULT_URL = "https://samwabluxury.com/my-vault"


@pytest.fixture
def boss(client: Client) -> Client:
    admin_login(client, make_admin())
    return client


def as_role(*role_names: str) -> Client:
    client = Client()
    admin_login(client, make_staff("staff@samwab.com", *role_names))
    return client


def html(response: Any) -> str:
    assert response.status_code == 200, response.status_code
    return str(response.content.decode())


def listed(response: Any) -> list[Any]:
    return list(response.context["cl"].result_list)


# ---------- reading a typed passport number ----------


@pytest.mark.parametrize(
    ("typed", "number"),
    [
        ("Nº 0000 49", 49),
        ("nº 0000 49", 49),
        ("N° 0000 49", 49),
        ("No. 49", 49),
        ("#49", 49),
        ("0000 49", 49),
        ("000049", 49),
        ("49", 49),
        ("  0042 17 ", 4217),
    ],
)
def test_a_passport_number_is_read_however_it_is_typed(typed: str, number: int) -> None:
    assert typed_number(typed) == number


@pytest.mark.parametrize("typed", ["", "   ", "Kelly", "0", "0000 00", "Nº", "12345678901", "49a"])
def test_other_words_are_not_a_passport_number(typed: str) -> None:
    assert typed_number(typed) is None


def test_it_is_printed_as_on_the_card() -> None:
    assert printed(49) == "0000 49"
    assert printed(421_701) == "4217 01"
    assert "Nº 0000 49" in passport_cell(Passport(passport_number=49))
    assert "No passport yet" in passport_cell(None)


# ---------- passport first ----------


def test_the_piece_list_leads_with_the_passport(boss: Client) -> None:
    checked = a_piece(title="Lady Dior Cannage")
    verified(checked)
    a_piece(title="Saint Jacques PM")

    page = boss.get("/admin/pieces/piece/")

    text = html(page)
    assert page.context["cl"].list_display[1] == "passport_no"  # after the tick box
    assert "Nº 0000 01" in text
    assert "No passport yet" in text
    assert text.index("samwab-passport") < text.index("Lady Dior Cannage")


@pytest.mark.parametrize("typed", ["Nº 0000 02", "0000 02", "2"])
def test_staff_find_a_piece_by_its_passport_number(boss: Client, typed: str) -> None:
    first, second = a_piece(title="Lady Dior"), a_piece(title="Saint Jacques")
    verified(first)
    verified(second)

    found = listed(boss.get("/admin/pieces/piece/", {"q": typed}))

    assert found == [second]


def test_searching_words_still_works(boss: Client) -> None:
    verified(a_piece(title="Lady Dior"))
    a_piece(title="Saint Jacques")

    found = listed(boss.get("/admin/pieces/piece/", {"q": "Saint"}))

    assert [piece.title for piece in found] == ["Saint Jacques"]


def test_the_piece_list_costs_the_same_queries_with_more_passports(boss: Client) -> None:
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    verified(a_piece(title="One"))
    with CaptureQueriesContext(connection) as few:
        html(boss.get("/admin/pieces/piece/"))
    for title in ("Two", "Three", "Four"):
        verified(a_piece(title=title))
    with CaptureQueriesContext(connection) as more:
        html(boss.get("/admin/pieces/piece/"))

    assert len(more) == len(few)


def test_the_listing_list_leads_with_the_passport(boss: Client) -> None:
    listing = live_listing()
    verified(listing.piece)

    page = boss.get("/admin/listings/listing/")

    assert page.context["cl"].list_display[1] == "passport_no"
    assert "Nº 0000 01" in html(page)
    assert listed(boss.get("/admin/listings/listing/", {"q": "Nº 0000 01"})) == [listing]


def paid_order(email: str = "ada@example.com", bag: int = 1) -> Order:
    order, _ = place_order(buyer(email), bag=[live_listing() for _ in range(bag)])
    stripe_says(order, "succeeded")
    order.refresh_from_db()
    mail.outbox.clear()
    return order


def test_the_order_list_leads_with_every_pieces_passport(boss: Client) -> None:
    order = paid_order(bag=2)
    for item in order.items.all():
        verified(item.piece)

    page = boss.get("/admin/orders/order/")

    text = html(page)
    assert page.context["cl"].list_display[1] == "passports"
    assert "Nº 0000 01" in text and "Nº 0000 02" in text
    assert order.order_number in text


def test_an_order_is_found_by_any_of_its_passports_once(boss: Client) -> None:
    order = paid_order(bag=2)
    other = paid_order("bisi@example.com")
    for made in (order, other):
        for item in made.items.all():
            verified(item.piece)

    assert listed(boss.get("/admin/orders/order/", {"q": "0000 02"})) == [order]
    assert listed(boss.get("/admin/orders/order/", {"q": order.order_number})) == [order]


def test_the_passport_list_finds_a_number(boss: Client) -> None:
    verified(a_piece(title="One"))
    second = verified(a_piece(title="Two"))

    assert listed(boss.get("/admin/passports/passport/", {"q": "Nº 0000 02"})) == [second]


# ---------- the Refunds list ----------


def refunded() -> Order:
    order = paid_order()
    refunds.refund_whole_and_relist(order, by=make_admin("fin2@samwab.com"), note="Test order")
    return order


def test_finance_see_every_refund_with_its_status(boss: Client) -> None:
    order = refunded()
    finance = as_role(roles.FINANCE)

    text = html(finance.get("/admin/orders/orderrefund/"))

    assert order.order_number in text
    assert "$12,500.00" in text
    assert "Sent" in text
    assert "fin2@samwab.com" in text


def test_support_see_refunds_too() -> None:
    refunded()

    assert as_role(roles.SUPPORT).get("/admin/orders/orderrefund/").status_code == 200


def test_intake_staff_do_not() -> None:
    assert as_role(roles.INTAKE_STAFF).get("/admin/orders/orderrefund/").status_code == 403


def test_refunds_are_never_made_or_changed_here(boss: Client) -> None:
    made = refunded().refunds.get()

    assert boss.get("/admin/orders/orderrefund/add/").status_code == 403
    page = boss.get(f"/admin/orders/orderrefund/{made.pk}/change/")
    assert page.status_code == 200
    assert page.context["has_change_permission"] is False
    assert boss.post(f"/admin/orders/orderrefund/{made.pk}/delete/").status_code == 403


def test_a_refund_row_links_to_its_order(boss: Client) -> None:
    order = refunded()

    assert f"/admin/orders/order/{order.pk}/change/" in html(boss.get("/admin/orders/orderrefund/"))


# ---------- the menu and the page titles ----------


def shown_menu(client: Client) -> dict[str, list[str]]:
    """Each group of the menu with the items this person sees (a group with none is
    hidden by unfold's own CSS, though its title is still in the page)."""
    groups = client.get("/admin/").context["sidebar_navigation"]
    menu = {
        group["title"]: [str(item["title"]) for item in group["items"] if item["has_permission"]]
        for group in groups
    }
    return {title: items for title, items in menu.items() if items}


def test_the_menu_puts_refunds_under_money_for_finance() -> None:
    menu = shown_menu(as_role(roles.FINANCE))

    assert "Refunds" in menu["Money"]
    assert "Intake" not in menu  # finance have no intake screens
    assert menu["Orders"] == ["Orders"]


def test_intake_staff_see_their_own_group() -> None:
    menu = shown_menu(as_role(roles.INTAKE_STAFF))

    assert "Pieces" in menu["Intake"]
    assert "Money" not in menu


def test_the_menu_is_in_job_order_for_a_superuser(boss: Client) -> None:
    assert list(shown_menu(boss)) == [
        "Samwab",
        "Intake",
        "Catalog",
        "Orders",
        "Money",
        "People",
        "Technical",
    ]


def test_a_list_has_a_serif_title(boss: Client) -> None:
    text = html(boss.get("/admin/listings/listing/"))

    assert '<h1 class="samwab-serif samwab-page-title">Pieces for sale</h1>' in text


def test_a_piece_page_is_titled_by_the_piece(boss: Client) -> None:
    piece = a_piece(title="Lady Dior Cannage")

    text = html(boss.get(f"/admin/pieces/piece/{piece.pk}/change/"))

    assert '<h1 class="samwab-serif samwab-page-title">Lady Dior Cannage</h1>' in text


def test_the_home_page_keeps_its_own_headings(boss: Client) -> None:
    assert "samwab-page-title" not in html(boss.get("/admin/"))


def test_a_step_page_says_what_it_does(boss: Client) -> None:
    order = paid_order()
    page = boss.post(
        "/admin/orders/order/", {"action": "refund", "_selected_action": [str(order.pk)]}
    )

    assert f'samwab-page-title">Refund order {order.order_number}</h1>' in html(page)


def test_pieces_are_still_registered_once() -> None:
    from django.contrib import admin

    assert Piece in admin.site._registry and Order in admin.site._registry
