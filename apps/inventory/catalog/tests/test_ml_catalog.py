"""Build E71: the ML catalog (catalog.0009) and the photo service's brand slugs."""

import importlib

import pytest
from django.apps import apps as django_apps

from apps.inventory.catalog import ml_slugs
from apps.inventory.catalog.models import Brand, ProductModel
from apps.inventory.catalog.tests.helpers import make_brand, make_category, make_product_model
from apps.platform.audit.models import AuditEvent

pytestmark = pytest.mark.django_db

migration = importlib.import_module("apps.inventory.catalog.migrations.0009_ml_catalog")


def run() -> None:
    migration.load(django_apps, None)


def test_a_fresh_database_gets_nothing() -> None:
    run()
    assert not Brand.objects.exists()


def test_loads_every_brand_and_model_into_bags() -> None:
    bags = make_category("Bags", slug="bags")
    run()
    assert Brand.objects.count() == 15
    assert ProductModel.objects.filter(category=bags, is_active=True).count() == 862
    aria = ProductModel.objects.get(brand__slug="coach", slug="aria")  # the ML team's test bag
    assert (aria.name, aria.brand.name) == ("Aria", "Coach")
    assert Brand.objects.get(slug="hermes").name == "Hermès"
    assert AuditEvent.objects.filter(action="catalog.brand.ml_catalog_loaded").count() == 15


def test_keeps_what_staff_set_and_switches_retired_rows_on() -> None:
    bags = make_category("Bags", slug="bags")
    shoes = make_category("Shoes", slug="shoes")
    chanel = make_brand("Chanel", is_active=False)
    flap = make_product_model(
        "Classic Flap (staff name)",
        brand=chanel,
        category=shoes,
        slug="classic-flap",
        is_active=False,
    )
    run()
    chanel.refresh_from_db()
    flap.refresh_from_db()
    assert chanel.is_active and flap.is_active
    assert (flap.name, flap.category) == ("Classic Flap (staff name)", shoes)
    assert ProductModel.objects.filter(brand=chanel).count() == 41
    assert ProductModel.objects.filter(brand=chanel, category=bags).count() == 40


def test_dior_goes_into_christian_dior() -> None:
    make_category("Bags", slug="bags")
    ours = make_brand("Christian Dior", slug="christian-dior")
    run()
    assert not Brand.objects.filter(slug="dior").exists()
    assert ProductModel.objects.filter(brand=ours).count() == 45
    assert ml_slugs.brand_for("dior") == ours
    assert ml_slugs.theirs(ours) == "dior"
    assert ml_slugs.ours("Dior") == "christian-dior"


def test_running_twice_changes_nothing_and_going_back_removes_only_its_rows() -> None:
    make_category("Bags", slug="bags")
    kept = make_brand("Coach")
    used = make_product_model("Tabby", brand=kept, category=make_category("Totes"), slug="tabby")
    run()
    run()
    assert ProductModel.objects.count() == 862
    migration.unload(django_apps, None)
    assert list(ProductModel.objects.all()) == [used]
    assert list(Brand.objects.all()) == [kept]
