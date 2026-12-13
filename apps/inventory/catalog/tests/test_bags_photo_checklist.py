"""Build E49: the bags photo checklist of the new sell flow (catalog.0008)."""

import importlib

import pytest
from django.apps import apps as django_apps

from apps.inventory.catalog.enums import ProtocolStatus
from apps.inventory.catalog.models import CaptureProtocol
from apps.inventory.catalog.tests.helpers import make_category, make_protocol, make_shot
from apps.platform.audit.models import AuditEvent

pytestmark = pytest.mark.django_db

MIGRATION = "apps.inventory.catalog.migrations.0008_bags_photo_checklist"
migration = importlib.import_module(MIGRATION)
FIGMA = [
    "front",
    "back",
    "side",
    "base",
    "inside",
    "brand_stamp",
    "date_code",
    "hardware",
    "stitching",
    "corners_wear",
    "what_came_with_it",
]


def run() -> None:
    migration.add_bags_checklist(django_apps, None)


def bags_checklists() -> list[CaptureProtocol]:
    return list(
        CaptureProtocol.objects.filter(category__slug="bags", product_model__isnull=True).order_by(
            "version"
        )
    )


def test_without_a_checklist_the_figmas_eleven_shots_go_into_use() -> None:
    make_category("Bags", slug="bags")

    run()

    [protocol] = bags_checklists()
    assert protocol.status == ProtocolStatus.ACTIVE
    assert protocol.version == 1
    shots = list(protocol.shots.order_by("sort_order"))
    assert [shot.code for shot in shots] == FIGMA
    assert [shot.is_required for shot in shots] == [True] * 9 + [False] * 2
    date_code = shots[6]
    assert not date_code.is_public  # a serial code is never on the listing
    assert shots[9].seller_benefit == "Shows wear honestly, so buyers ask less."
    assert {shot.min_long_edge for shot in shots} == {1500, 2000}
    actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert actions == {"catalog.captureprotocol.created", "catalog.captureprotocol.activated"}
    assert AuditEvent.objects.filter(actor__isnull=True).count() == 2


def test_the_same_checklist_already_in_use_changes_nothing() -> None:
    bags = make_category("Bags", slug="bags")
    current = make_protocol(bags, status=ProtocolStatus.ACTIVE)
    for order, code in enumerate(FIGMA, start=1):
        make_shot(current, code, sort_order=order)

    run()

    assert bags_checklists() == [current]
    assert not AuditEvent.objects.exists()


def test_staffs_own_checklist_stays_in_use_and_ours_waits_as_a_draft() -> None:
    bags = make_category("Bags", slug="bags")
    theirs = make_protocol(bags, version=2, status=ProtocolStatus.ACTIVE)
    make_shot(theirs, "heat_stamp")

    run()

    older, ours = bags_checklists()
    assert older == theirs
    assert older.status == ProtocolStatus.ACTIVE
    assert ours.version == 3
    assert ours.status == ProtocolStatus.DRAFT
    assert ours.shots.count() == 11


def test_without_a_bags_category_nothing_happens() -> None:
    make_category("Watches", slug="watches")

    run()

    assert not CaptureProtocol.objects.exists()


def test_going_back_removes_only_an_unused_checklist_it_added() -> None:
    bags = make_category("Bags", slug="bags")
    run()
    staff_draft = make_protocol(bags, version=5)

    migration.remove_bags_checklist(django_apps, None)

    assert bags_checklists() == [staff_draft]
