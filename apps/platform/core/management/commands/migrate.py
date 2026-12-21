"""Django's ``migrate``, but a migration waits at most ``MIGRATE_LOCK_TIMEOUT`` for a lock
(build E60). On PostgreSQL a busy table used to make the Render deploy hang without a
word; now it fails within seconds with "canceling statement due to lock timeout", and
the deploy can simply be run again. Other databases: unchanged."""

from typing import Any

from django.conf import settings
from django.core.management.commands.migrate import Command as DjangoMigrate
from django.db import connections


class Command(DjangoMigrate):
    def handle(self, *args: Any, **options: Any) -> None:
        connection = connections[options["database"]]
        timeout = settings.MIGRATE_LOCK_TIMEOUT
        if connection.vendor == "postgresql" and timeout:
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('lock_timeout', %s, false)", [timeout])
        super().handle(*args, **options)
