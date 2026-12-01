"""Several steps at once (build E25): tick the steps, run them on every selected piece.

The lead (1 Dec): running "on its way", "received", "put in the vault" and "verified"
one after the other is too slow. The action "Run several steps…" shows the four
steps as checkboxes; each ticked step runs in path order for every selected piece,
through the same services as the single actions, so each is still checked and
recorded on its own.
"""

from typing import Any

import pytest
from django.contrib.messages import get_messages
from django.test import Client

from apps.inventory.passports.tests.helpers import a_piece as make_piece
from apps.inventory.pieces.models import Piece
from apps.platform.audit.models import AuditEvent
from apps.users.accounts.tests.helpers import admin_login, make_staff

pytestmark = pytest.mark.django_db

LIST = "/admin/pieces/piece/"
ACTION = "run_steps"
ALL = ["in_transit", "at_intake", "in_vault", "verify"]


def ask(client: Client, *pieces: Piece) -> Any:
    """Choosing the action from the list: the page with the checkboxes."""
    return client.post(LIST, {"action": ACTION, "_selected_action": [str(p.pk) for p in pieces]})


def run(client: Client, steps: list[str], *pieces: Piece) -> Any:
    return client.post(
        LIST,
        {
            "action": ACTION,
            "_selected_action": [str(p.pk) for p in pieces],
            "run": "yes",
            "steps": steps,
        },
        follow=True,
    )


def notes(response: Any) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


def fresh(piece: Piece) -> Piece:
    piece.refresh_from_db()
    return piece


@pytest.fixture
def lead(client: Client) -> Client:
    """Books pieces in and checks them: intake staff and reviewer."""
    admin_login(client, make_staff("lead@samwab.com", "intake_staff", "reviewer"))
    return client


def test_choosing_the_action_shows_the_steps_as_checkboxes(lead: Client) -> None:
    pieces = [make_piece(title="Chanel Vanity"), make_piece(title="Sarah Wallet")]

    page = ask(lead, *pieces).content.decode()

    for step in ALL:
        assert f'value="{step}"' in page
    assert "Chanel Vanity" in page
    assert "Sarah Wallet" in page
    assert "Run the ticked steps" in page


def test_every_ticked_step_runs_on_every_piece(lead: Client) -> None:
    pieces = [make_piece(), make_piece()]

    response = run(lead, ALL, *pieces)

    for piece in pieces:
        assert fresh(piece).custody_status == "in_vault"
        assert piece.verification_status == "verified"
        assert piece.passport.printed_number
    moves = AuditEvent.objects.filter(action="pieces.piece.custody_moved").count()
    assert moves == 6  # three moves each, recorded one by one
    said = notes(response)
    assert len(said) == 2  # one line per piece
    for piece in pieces:
        assert (
            f"{piece}: on its way, received at intake, in the vault, verified "
            f"(passport Nº {piece.passport.printed_number})."
        ) in said


def test_only_the_ticked_steps_run(lead: Client) -> None:
    piece = make_piece()

    run(lead, ["in_transit", "at_intake"], piece)

    assert fresh(piece).custody_status == "at_intake"
    assert piece.verification_status == "unverified"


def test_steps_already_done_are_skipped_not_refused(lead: Client) -> None:
    piece = make_piece()
    run(lead, ["in_transit", "at_intake", "in_vault"], piece)

    response = run(lead, ALL, piece)

    assert fresh(piece).verification_status == "verified"
    assert notes(response) == [f"{piece}: verified (passport Nº {piece.passport.printed_number})."]


def test_a_step_that_cannot_happen_stops_that_piece_only(lead: Client) -> None:
    stuck = make_piece()
    stuck.custody_status = "with_buyer"
    stuck.save(update_fields=["custody_status"])
    fine = make_piece()

    response = run(lead, ["in_vault", "verify"], stuck, fine)

    assert fresh(stuck).verification_status == "unverified"  # nothing after the refusal
    assert fresh(fine).custody_status == "with_owner"  # in_vault needs at_intake first
    said = notes(response)
    assert any(str(stuck) in note and "stopped at" in note for note in said)


def test_a_piece_skips_steps_it_has_passed_and_runs_the_rest(lead: Client) -> None:
    piece = make_piece()
    run(lead, ["in_transit"], piece)

    run(lead, ["in_transit", "at_intake", "in_vault"], piece)

    assert fresh(piece).custody_status == "in_vault"


def test_verifying_a_piece_already_checked_says_so(lead: Client) -> None:
    piece = make_piece()
    run(lead, ["verify"], piece)

    response = run(lead, ["verify"], piece)

    assert "already recorded (verified)" in notes(response)[0]


def test_no_step_ticked_asks_again(lead: Client) -> None:
    piece = make_piece()

    page = run(lead, [], piece).content.decode()

    assert "Tick at least one step." in page
    assert fresh(piece).custody_status == "with_owner"


def test_an_unknown_step_is_ignored(lead: Client) -> None:
    piece = make_piece()

    run(lead, ["in_transit", "sold"], piece)

    assert fresh(piece).custody_status == "in_transit"


def test_intake_staff_see_no_verify_box_and_cannot_verify(client: Client) -> None:
    admin_login(client, make_staff("intake@samwab.com", "intake_staff"))
    piece = make_piece()

    page = ask(client, piece).content.decode()
    run(client, ALL, piece)

    assert 'value="verify"' not in page
    assert fresh(piece).custody_status == "in_vault"
    assert piece.verification_status == "unverified"


def test_staff_who_cannot_change_pieces_do_not_get_the_action(client: Client) -> None:
    admin_login(client, make_staff("finance@samwab.com", "finance"))
    piece = make_piece()

    run(client, ALL, piece)

    assert fresh(piece).custody_status == "with_owner"


def test_the_list_offers_the_action(lead: Client) -> None:
    make_piece()  # the admin shows its actions only above a list with rows

    assert "Run several steps" in lead.get(LIST).content.decode()


def test_a_piece_with_nothing_left_to_do_is_told_so(lead: Client) -> None:
    piece = make_piece()
    run(lead, ["in_transit", "at_intake", "in_vault"], piece)

    response = run(lead, ["in_transit", "at_intake", "in_vault"], piece)

    assert notes(response) == [f"{piece}: nothing to do, every ticked step is done."]
