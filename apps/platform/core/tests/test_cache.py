"""The shared cache (build E74): a table in the database, made by migration core.0001, so
sign-in limits and rate limits are the same in every worker and survive restarts."""

from typing import Any, cast

import pytest
from django.core.cache import caches
from django.core.cache.backends.db import DatabaseCache
from django.db import connection
from django.test import override_settings

from configurations.settings import base

LIVE_CACHES = cast(dict[str, dict[str, Any]], base.CACHES)
DATABASE_CACHE = {
    "default": LIVE_CACHES["default"],
    "local": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
}


def test_the_live_site_shares_one_cache_in_the_database() -> None:
    shared = LIVE_CACHES["default"]
    assert shared["BACKEND"] == "django.core.cache.backends.db.DatabaseCache"
    assert shared["LOCATION"] == "django_cache"
    assert shared["OPTIONS"]["MAX_ENTRIES"] >= 10000  # Django's 300 would drop live counts
    assert LIVE_CACHES["local"]["BACKEND"] == "django.core.cache.backends.locmem.LocMemCache"


def _tables() -> list[str]:
    return connection.introspection.table_names()


@pytest.mark.django_db(transaction=True)
def test_the_migration_makes_the_table_and_going_back_removes_it() -> None:
    from importlib import import_module

    migration = import_module("apps.platform.core.migrations.0001_cache_table")

    class Editor:
        def __init__(self) -> None:
            self.connection = connection

        def execute(self, sql: str) -> None:
            with connection.cursor() as cursor:
                cursor.execute(sql)

    with override_settings(CACHES=DATABASE_CACHE):
        migration.create(None, Editor())
        migration.create(None, Editor())  # again: nothing changes
        assert "django_cache" in _tables()

        shared = caches["default"]
        assert isinstance(shared, DatabaseCache)
        shared.set("wrong-codes:ada", 3, 60)
        assert caches["default"].get("wrong-codes:ada") == 3
        assert shared.add("error-alert:x", 1, 60) is True
        assert shared.add("error-alert:x", 1, 60) is False  # what alerts rely on

        migration.remove(None, Editor())
        assert "django_cache" not in _tables()


def test_the_status_page_never_uses_the_database_cache(monkeypatch: Any) -> None:
    from apps.platform.core import status

    calls: list[str] = []

    def database() -> str:
        calls.append("db")
        return "working"

    monkeypatch.setattr(status, "_database", database)
    monkeypatch.setattr(status, "_payments", lambda: "working")

    status.current()
    status.current()

    assert calls == ["db"]
    assert caches["local"].get(status.CACHE_KEY) is not None
    assert caches["default"].get(status.CACHE_KEY) is None
