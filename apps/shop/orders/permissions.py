"""Orders in the admin site: support (handling orders) and finance (the owners) look.

Nobody edits an order there: orders change through the buyer and the payment
provider. The one staff step is the hand-over to the buyer's courier (build E31):
``intake_staff`` (who keep the vault) get ``hand_over_order`` and see orders and
their couriers.
"""

from apps.users.accounts import roles
from apps.users.accounts.permissions import Grants

ROLE_PERMISSIONS: Grants = {
    # Build E34: support decide not-as-described claims.
    roles.SUPPORT: {
        "order": ("view", "decide_return"),
        "shipment": ("view",),
        "orderrefund": ("view",),
        "orderreturn": ("view",),
    },
    # Build E33: finance (and superusers) refund orders from the admin.
    roles.FINANCE: {
        "order": ("view", "refund"),
        "shipment": ("view",),
        "orderrefund": ("view",),
        "orderreturn": ("view",),
    },
    # Build E34: intake record deliveries, in-person hand-overs and returns checked in.
    roles.INTAKE_STAFF: {
        "order": ("view", "hand_over", "mark_delivered", "receive_return"),
        "shipment": ("view",),
        "orderreturn": ("view",),
    },
}
