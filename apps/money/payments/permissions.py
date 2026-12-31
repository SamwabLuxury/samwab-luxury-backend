"""Payments in the admin site: shown read-only inside an order, for support and finance;
chargebacks (build E74) read-only too."""

from apps.users.accounts import roles
from apps.users.accounts.permissions import Grants

ROLE_PERMISSIONS: Grants = {
    roles.SUPPORT: {"payment": ("view",), "dispute": ("view",)},
    # Build E74: finance see chargebacks (Money → Chargebacks) and answer them in Stripe.
    roles.FINANCE: {"payment": ("view",), "dispute": ("view",)},
}
