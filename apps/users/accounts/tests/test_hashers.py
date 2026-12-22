"""Build E66: a sign-in's password check uses 19 MiB, not 100 MiB, and old passwords still work."""

import pytest
from django.contrib.auth.hashers import Argon2PasswordHasher, check_password, identify_hasher
from django.test import override_settings

from apps.users.accounts.hashers import SamwabArgon2PasswordHasher
from apps.users.accounts.models import User

pytestmark = pytest.mark.django_db

LIVE = [
    "apps.users.accounts.hashers.SamwabArgon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]


def params(encoded: str) -> dict[str, int]:
    # argon2$argon2id$v=19$m=19456,t=2,p=1$salt$hash
    return {k: int(v) for k, v in (pair.split("=") for pair in encoded.split("$")[3].split(","))}


def test_the_live_settings_use_owasps_minimum() -> None:
    from django.conf import settings

    from configurations.settings import base

    assert base.PASSWORD_HASHERS[:2] == LIVE
    # Only one "argon2" hasher, or Django reads with the wrong one and re-hashes every time.
    assert "django.contrib.auth.hashers.Argon2PasswordHasher" not in base.PASSWORD_HASHERS
    assert settings is not None


@override_settings(PASSWORD_HASHERS=LIVE)
def test_a_new_password_is_hashed_with_19_mib() -> None:
    user = User.objects.create_user(
        email="new@example.com",
        password="a-long-passphrase",  # noqa: S106 (made up)
    )

    assert user.password.startswith("argon2$argon2id$")
    assert params(user.password) == {"m": 19456, "t": 2, "p": 1}
    assert isinstance(identify_hasher(user.password), SamwabArgon2PasswordHasher)


@override_settings(PASSWORD_HASHERS=LIVE)
def test_an_old_password_still_works_and_is_rehashed_at_sign_in() -> None:
    old = Argon2PasswordHasher().encode("a-long-passphrase", Argon2PasswordHasher().salt())
    assert params(old) == {"m": 102400, "t": 2, "p": 8}
    user = User.objects.create_user(email="old@example.com", password=None)
    User.objects.filter(pk=user.pk).update(password=old)
    user.refresh_from_db()

    assert user.check_password("a-long-passphrase")  # Django re-hashes it here

    user.refresh_from_db()
    assert params(user.password) == {"m": 19456, "t": 2, "p": 1}
    once = user.password
    assert user.check_password("a-long-passphrase")
    user.refresh_from_db()
    assert user.password == once  # not re-hashed again
    assert check_password("a-long-passphrase", user.password)
    assert not user.check_password("wrong-passphrase")
