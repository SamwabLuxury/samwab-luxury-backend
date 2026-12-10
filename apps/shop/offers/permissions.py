"""Staff can read offers and conversations (support, disputes); nobody edits them in
the admin: every change goes through the offer rules."""

from apps.users.accounts import roles
from apps.users.accounts.permissions import Grants

READ = ("view",)
ROLE_PERMISSIONS: Grants = {
    roles.SUPPORT: {
        "conversation": READ,
        "message": READ,
        "offer": READ,
        "listingreservation": READ,
    },
    roles.REVIEWER: {"conversation": READ, "message": READ, "offer": READ},
}
