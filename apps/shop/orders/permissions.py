"""Orders in the admin site: support (handling orders) and finance (the owners) look.

Nobody edits an order there: orders change through the buyer and the payment
provider. The one staff step is the hand-over to the buyer's courier (build E31):
``intake_staff`` (who keep the vault) get ``hand_over_order`` and see orders and
their couriers.
"""

from apps.users.accounts import roles
from apps.users.accounts.permissions import Grants

ROLE_PERMISSIONS: Grants = {
    roles.SUPPORT: {"order": ("view",), "shipment": ("view",), "orderrefund": ("view",)},
    # Build E33: finance (and superusers) refund orders from the admin.
    roles.FINANCE: {"order": ("view", "refund"), "shipment": ("view",), "orderrefund": ("view",)},
    roles.INTAKE_STAFF: {"order": ("view", "hand_over"), "shipment": ("view",)},
}
