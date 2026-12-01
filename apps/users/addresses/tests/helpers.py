from typing import Any

from apps.users.accounts.models import User
from apps.users.addresses import services
from apps.users.addresses.models import Address


def make_user(email: str = "ada@example.com") -> User:
    """A member who has finished signing up: password set, email verified (E26)."""
    from allauth.account.models import EmailAddress

    found = User.objects.filter(email=email).first()
    if found:
        return found
    user = User.objects.create_user(email, "correct-horse-battery-9")
    EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


def make_address(user: User | None = None, **fields: Any) -> Address:
    """A delivery address in Lagos, saved through the service."""
    fields = {
        "recipient_name": "Adaeze Obi",
        "line1": "12 Admiralty Way",
        "city": "Lagos",
        "region": "Lagos",
        "postal_code": "106104",
        "country": "NG",
        **fields,
    }
    return services.add_address(user or make_user(), **fields)
