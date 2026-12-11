"""Build E48: the migration that deletes the old, unused, inactive "Bag" category.

It deletes it only while it is inactive, named exactly "Bag" and unused, records it in the audit
log, and touches nothing else.
"""

import importlib

import pytest
from django.apps import apps as django_apps

from apps.inventory.catalog.models import Category
from apps.inventory.catalog.tests.helpers import make_category, make_product_model
from apps.inventory.pieces.tests.helpers import make_piece
from apps.platform.audit.models import AuditEvent

pytestmark = pytest.mark.django_db

migration = importlib.import_module(
    "apps.inventory.catalog.migrations.0007_remove_old_bag_category"
)


def run() -> None:
    migration.remove_old_bag(django_apps, None)


def test_the_unused_inactive_bag_is_deleted_and_recorded() -> None:
    bags = make_category("Bags", slug="bags")
    old_bag = make_category("Bag", slug="bag", is_active=False)
    old_id = old_bag.pk

    run()

    assert not Category.objects.filter(pk=old_id).exists()
    assert Category.objects.filter(pk=bags.pk, name="Bags", is_active=True).exists()
    event = AuditEvent.objects.get(object_id=old_id)
    assert event.action == "catalog.category.deleted"
    assert event.actor is None  # the system, not a person
    assert event.changes == {"name": "Bag", "slug": "bag", "by": "migration catalog.0007"}


def test_an_active_bag_is_left_alone() -> None:
    bag = make_category("Bag", slug="bag", is_active=True)

    run()

    assert Category.objects.filter(pk=bag.pk).exists()
    assert not AuditEvent.objects.exists()


def test_a_bag_with_a_piece_is_left_alone() -> None:
    old_bag = make_category("Bag", slug="bag", is_active=False)
    make_piece(category=old_bag)

    run()

    assert Category.objects.filter(pk=old_bag.pk).exists()
    assert not AuditEvent.objects.filter(action="catalog.category.deleted").exists()


def test_a_bag_with_a_design_is_left_alone() -> None:
    old_bag = make_category("Bag", slug="bag", is_active=False)
    make_product_model(category=old_bag)

    run()

    assert Category.objects.filter(pk=old_bag.pk).exists()


def test_a_bag_with_a_sub_category_is_left_alone() -> None:
    old_bag = make_category("Bag", slug="bag", is_active=False)
    make_category("Totes", slug="totes", parent=old_bag)

    run()

    assert Category.objects.filter(pk=old_bag.pk).exists()


def test_bags_and_other_retired_categories_are_kept() -> None:
    bags = make_category("Bags", slug="bags", is_active=False)
    watches = make_category("Watch", slug="watch", is_active=False)

    run()

    assert Category.objects.filter(pk__in=[bags.pk, watches.pk]).count() == 2
