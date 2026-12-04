"""The allowed order status moves. Services check these before any change.

Waiting for payment -> paid or cancelled; a cancelled order whose money arrived
anyway -> refunded; paid -> shipped when staff hand it to the buyer's courier (build
E31); paid or shipped -> refunded once every cent has gone back to the buyer (build
E33: refunds from the admin). Later builds add delivery, returns and the vault moves.
"""

from apps.platform.core.state_machine import StateMachine
from apps.shop.orders.enums import OrderStatus as S

ORDER = StateMachine(
    "order",
    {
        S.PENDING_PAYMENT: {S.PAID, S.CANCELLED},
        S.PAID: {S.SHIPPED, S.REFUNDED},
        S.SHIPPED: {S.REFUNDED},
        S.CANCELLED: {S.REFUNDED},
    },
)
