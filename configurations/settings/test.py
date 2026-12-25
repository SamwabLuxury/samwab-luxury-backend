"""Settings for automated tests (pytest and CI)."""

import os

# Tests must not depend on a developer's .env file.
os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-key-never-used-outside-tests")
# Tests never call Stripe: payments go to an in-memory fake unless a test says otherwise.
os.environ.setdefault("DJANGO_PAYMENT_PROVIDER", "fake")
os.environ.setdefault(
    "DJANGO_FIELD_ENCRYPTION_KEYS", "i_UVkyyO7uKcC3RJ1QVaTgS3GFtCyix6-8zBMYWbADI="
)

from .base import *
from .base import env

# CI also runs every test on PostgreSQL, the production database, by setting
# DATABASE_URL (for example postgres://user:password@localhost:5432/samwab).
# Without it, tests use SQLite as on your own machine.
if "DATABASE_URL" in os.environ:
    DATABASES = {"default": env.db("DATABASE_URL")}

# Tests never run collectstatic; skip WhiteNoise's start-up scan (WhiteNoise docs).
WHITENOISE_AUTOREFRESH = True

# Build E74: the live site's shared cache is a database table (base.py). Tests keep it in
# memory, so tests that never touch the database still can clear it (apps/conftest.py);
# apps/platform/core/tests/test_cache.py checks the real table on its own.
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "shared"},
    "local": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "local"},
}

# Alerts are off in tests whatever a developer's .env says; their tests switch them on.
ERROR_ALERT_EMAIL = ""
FINANCE_ALERT_EMAIL = ""

# Fast hashing keeps tests quick. Never use this outside tests.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Tests keep photos in a temporary folder on disk (apps/conftest.py), never on
# Cloudinary, even if .env has a CLOUDINARY_URL.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Courier pickups may be at any time in tests (many tests book "tomorrow, now"); the
# hand-over hours have their own tests with the hours switched on (build E46).
VAULT_HANDOVER_HOURS = {}
