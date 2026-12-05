"""Business time limits and default rates, kept in one place.

Services read these when they create an order and copy the resulting deadline
onto the order. Changing a value here affects new orders only; orders that
already exist keep the deadline they were given.

The client has not confirmed these numbers as final. Change them here and
nowhere else.
"""

from datetime import timedelta
from typing import Final

# How long a reservation deposit holds a piece before the rest must be paid.
RESERVATION_WINDOW: Final = timedelta(minutes=60)

# How long a buyer has to ask for a return, counted from delivery (the owners, 5 Dec
# 2026: 12 hours from when the piece is delivered; build E34).
RETURN_WINDOW: Final = timedelta(hours=12)

# How long the money from a vault trade is held before the seller is paid.
VAULT_TRADE_HOLDING_PERIOD: Final = timedelta(days=7)

# The reservation deposit as a share of the price, in basis points (5,000 = 50%).
# Staff can set a different rate on a fee schedule; this is the starting value.
DEFAULT_RESERVATION_DEPOSIT_BPS: Final = 5_000

# How long an unpaid checkout holds a piece before it goes back on sale
# (the lead, 23 Nov 2026). Not the reservation above, which needs a deposit.
CHECKOUT_HOLD: Final = timedelta(minutes=15)

# The most pieces one order (one payment) may hold (build E27). Bag errors say "10".
MAX_PIECES_PER_ORDER: Final = 10

# "Back in the vault this week": pieces put on sale this recently (build E28).
NEW_THIS_WEEK: Final = timedelta(days=7)
