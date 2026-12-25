"""The shared cache's table (build E74).

Django's database cache needs its table made by ``createcachetable``. Render's build
runs ``migrate``, not that command, so this migration runs it: the table appears with
the deploy, on Neon and on every developer's machine. ``createcachetable`` skips a table
that already exists, so running it again changes nothing. Going back removes it.
"""

from typing import Any

from django.core.management import call_command
from django.db import migrations

TABLE = "django_cache"


def create(apps: Any, schema_editor: Any) -> None:
    call_command("createcachetable", database=schema_editor.connection.alias, verbosity=0)


def remove(apps: Any, schema_editor: Any) -> None:
    name = schema_editor.connection.ops.quote_name(TABLE)
    schema_editor.execute(f"DROP TABLE IF EXISTS {name}")  # noqa: S608 (a fixed name)


class Migration(migrations.Migration):
    dependencies: list[tuple[str, str]] = []

    operations = [migrations.RunPython(create, remove)]
