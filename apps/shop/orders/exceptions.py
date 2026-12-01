from apps.platform.core.exceptions import AppError, ConflictError


class ListingUnavailableError(ConflictError):
    code = "listing_unavailable"
    message = (
        "Sorry, this piece isn't available right now. "
        "It may have sold, or someone else may be checking out."
    )


class OrderNotCancellableError(ConflictError):
    code = "order_not_cancellable"
    message = "This order can no longer be cancelled. If you need help, please contact us."


class OrderAlreadyPaidError(ConflictError):
    code = "order_already_paid"
    message = "Good news: your payment went through, so your order is confirmed."


class ReservationNotAvailableError(AppError):
    code = "reservation_not_available"
    message = "Reserving isn't available. Please pay in full to buy this piece."


class DropNotOpenError(AppError):
    code = "drop_not_open"
    message = (
        "This piece is part of a drop that isn't open to you yet. "
        "Mailing-list members get in first."
    )


class DeliveryChoiceNotAvailableError(AppError):
    code = "delivery_choice_not_available"
    message = "For now, please choose to send your own courier to collect your piece."


class TermsNotAcceptedError(AppError):
    code = "terms_not_accepted"
    message = "Please read and accept our terms and returns policy before you pay."


class EmailNotVerifiedError(AppError):
    """Build E26: with "Verify later" she may be signed in unverified; paying waits."""

    code = "email_not_verified"
    message = (
        "Verify your email before you pay. Enter the 6-digit code we sent you, "
        "or send a new code from your account."
    )


class CannotBuyOwnListingError(AppError):
    code = "cannot_buy_own_listing"
    message = "You can't buy a piece you're selling."


class BagNotValidError(AppError):
    """Build E27: an order is 1 to MAX_PIECES_PER_ORDER different pieces, in one currency."""

    code = "bag_not_valid"
    message = (
        "Your bag can't be paid for as it is. Check that each piece is in it once, "
        "and that it holds no more than 10 pieces."
    )
