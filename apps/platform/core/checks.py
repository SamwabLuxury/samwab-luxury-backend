"""System checks: problems Django reports at start-up (``manage.py check``)."""

import re
from typing import Any

from django.conf import settings
from django.core.checks import Error, register

from apps.platform.core import encryption


@register()
def check_field_encryption_keys(app_configs: Any, **kwargs: Any) -> list[Error]:
    """The encryption keys must exist and be valid, or encrypted columns cannot be used."""
    return [
        Error(
            problem,
            hint='Make a key with: python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"',
            id="core.E001",
        )
        for problem in encryption.key_problems(list(settings.FIELD_ENCRYPTION_KEYS))
    ]


JOBS_SECRET_SHAPE = re.compile(r"[A-Za-z0-9_-]{32,}")


@register()
def check_jobs_secret(app_configs: Any, **kwargs: Any) -> list[Error]:
    """The jobs address (build E30) is only as safe as its secret: long and random."""
    secret = settings.JOBS_SECRET
    if not secret or JOBS_SECRET_SHAPE.fullmatch(secret):
        return []
    return [
        Error(
            "DJANGO_JOBS_SECRET must be at least 32 letters, digits, '-' or '_'.",
            hint='Make one with: python -c "import secrets; print(secrets.token_urlsafe(32))"',
            id="core.E002",
        )
    ]
