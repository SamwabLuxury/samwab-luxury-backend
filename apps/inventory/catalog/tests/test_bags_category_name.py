"""Build E37 (decision D101): the migration that names the bags category "Bags".

It renames the category with the slug ``bags`` only while it is still called
"Serpenti Forever", records it in the audit log, and touches nothing else.
"""

import importlib

import pytest
from django.apps import apps as django_apps

from apps.inventory.catalog.models import Category
from apps.inventory.catalog.tests.helpers import make_category
from apps.platform.audit.models import AuditEvent

pytestmark = pytest.mark.django_db

migration = importlib.import_module("apps.inventory.catalog.migrations.0005_bags_category_name")


def run() -> None:
    migration.rename_bags(django_apps, None)


def test_the_wrong_name_becomes_bags_and_is_recorded() -> None:
    bags = make_category("Serpenti Forever", slug="bags")

    run()

    bags.refresh_from_db()
    assert bags.name == "Bags" and bags.slug == "bags" and bags.is_active
    event = AuditEvent.objects.get(object_id=bags.pk)
    assert event.action == "catalog.category.changed"
    assert event.actor is None  # the system, not a person
    assert event.changes["name"] == {"from": "Serpenti Forever", "to": "Bags"}


def test_a_name_already_fixed_by_hand_is_left_alone() -> None:
    bags = make_category("Handbags", slug="bags")

    run()

    bags.refresh_from_db()
    assert bags.name == "Handbags"
    assert not AuditEvent.objects.filter(object_id=bags.pk).exists()


def test_only_the_bags_slug_is_renamed() -> None:
    other = make_category("Serpenti Forever", slug="serpenti-forever")
    old_bag = make_category("Bag", slug="bag", is_active=False)

    run()

    other.refresh_from_db()
    old_bag.refresh_from_db()
    assert other.name == "Serpenti Forever"
    assert (old_bag.name, old_bag.is_active) == ("Bag", False)  # left for the lead to decide
    assert not AuditEvent.objects.exists()


def test_running_it_again_changes_nothing() -> None:
    make_category("Serpenti Forever", slug="bags")

    run()
    run()

    assert Category.objects.get(slug="bags").name == "Bags"
    assert AuditEvent.objects.count() == 1


def test_no_bags_category_is_fine() -> None:
    run()

    assert not Category.objects.exists()


def test_going_back_keeps_the_right_name() -> None:
    operation = migration.Migration.operations[0]

    assert operation.reverse_code is not None  # reversible: going back is allowed
    assert operation.reverse_code.__name__ == "noop"


@pytest.mark.django_db(transaction=True)
def test_the_real_migration_renames_it() -> None:
    """Forward from 0004 with the migration's own (historical) models, as on Render."""
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    before = [("catalog", "0004_alter_captureprotocol_options_and_more")]
    after = [("catalog", "0005_bags_category_name")]
    executor = MigrationExecutor(connection)
    try:
        executor.migrate(before)
        executor.loader.build_graph()
        old = executor.loader.project_state(before).apps
        bags = old.get_model("catalog", "Category").objects.create(
            name="Serpenti Forever", slug="bags"
        )

        executor = MigrationExecutor(connection)
        executor.migrate(after)

        renamed = Category.objects.get(pk=bags.pk)
        assert renamed.name == "Bags"
        assert renamed.updated_at > bags.updated_at
        assert AuditEvent.objects.filter(object_id=bags.pk).count() == 1
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
