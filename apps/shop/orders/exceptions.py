from apps.platform.core.exceptions import AppError, ConflictError, NotFoundError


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


# ---------- After payment: the courier and the hand-over (build E31) ----------


class CourierNotNeededYetError(ConflictError):
    code = "courier_not_needed_yet"
    message = "A courier can be booked once the order is paid and is going to your own courier."


class AlreadyHandedOverError(ConflictError):
    code = "already_handed_over"
    message = "This order is already with your courier, so the booking can't change now."


class CollectionOutsideHoursError(AppError):
    """Build E46: the pickup falls outside the vault's hand-over hours."""

    code = "collection_outside_hours"
    message = "Please choose a time when the vault hands over."


class CollectionTimePastError(AppError):
    code = "collection_time_past"
    message = "Please choose a collection time in the future."


class NoCourierBookedError(ConflictError):
    code = "no_courier_booked"
    message = "The buyer hasn't booked a courier yet. Ask her to add the booking to her order."


class CourierAgentMismatchError(AppError):
    code = "courier_agent_mismatch"
    message = (
        "The agent's name doesn't match the buyer's booking. Check the agent's ID, "
        "or ask the buyer to update the booking."
    )


class AgentNameRequiredError(AppError):
    code = "agent_name_required"
    message = "Please type the name of the courier's agent who is collecting."


class SealNumberRequiredError(AppError):
    code = "seal_number_required"
    message = "Please type the number on the seal you put on the parcel."


class SealNumberTooLongError(AppError):
    code = "seal_number_too_long"
    message = "The seal number can be up to 30 characters."


class TrackingNumberRequiredError(AppError):
    code = "tracking_number_required"
    message = "Please type the courier's tracking number: the buyer did not give one."


class PieceNotInVaultError(ConflictError):
    code = "piece_not_in_vault"
    message = "A piece in this order is not in the vault, so it can't be handed over."


class VideoLinkInvalidError(AppError):
    code = "video_link_invalid"
    message = "Please paste the video's full web address, as your browser shows it."


# ---------- refunds from the admin (build E33) ----------


class OrderNotRefundableError(ConflictError):
    code = "order_not_refundable"
    message = "This order can't be refunded: it isn't paid, or it was already closed."


class AlreadyRefundedError(ConflictError):
    code = "already_refunded"
    message = "Everything on this order has already been refunded."


class NoPiecesChosenError(AppError):
    code = "refund_pieces_required"
    message = "Choose at least one piece to refund."


class PieceAlreadyRefundedError(ConflictError):
    code = "piece_already_refunded"
    message = "A piece you chose has already been refunded."


class RefundAmountInvalidError(AppError):
    code = "refund_amount_invalid"
    message = "Type an amount greater than zero and no more than what is left to refund."


class RefundReasonRequiredError(AppError):
    code = "refund_reason_required"
    message = "Choose why you are refunding. For “Other”, add a note."


class CannotRelistError(AppError):
    code = "cannot_relist"
    message = "This piece can't go back on sale: it is no longer in the vault."


class NoPaymentToRefundError(ConflictError):
    code = "no_payment_to_refund"
    message = "This order has no completed payment to refund."


# ---------- delivery, the return window and returns (build E34) ----------


class NotOnItsWayError(ConflictError):
    code = "not_on_its_way"
    message = "This order hasn't been handed to your courier yet."


class AlreadyDeliveredError(ConflictError):
    code = "already_delivered"
    message = "This order is already marked delivered."


class DeliveryTimeInvalidError(AppError):
    code = "delivery_time_invalid"
    message = "The delivery time must be after the hand-over and not in the future."


class NotCollectingInPersonError(ConflictError):
    code = "not_collecting_in_person"
    message = "This order isn't being collected in person."


class CollectorNameRequiredError(AppError):
    code = "collector_name_required"
    message = "Type the name of the person collecting it, as on their photo ID."


class CollectorMismatchError(AppError):
    code = "collector_mismatch"
    message = "That name isn't the one booked to collect this order. Check their photo ID."


class IdNotCheckedError(AppError):
    code = "id_not_checked"
    message = "Check the collector's photo ID before handing the order over."


class ReturnWindowClosedError(ConflictError):
    code = "return_window_closed"
    message = "The 12 hours to ask for a return have passed."


class NotDeliveredYetError(ConflictError):
    code = "not_delivered_yet"
    message = "You can ask for a return once the order has been delivered."


class ReturnAlreadyAskedError(ConflictError):
    code = "return_already_requested"
    message = "You've already asked to return this order."


class ReturnChecksError(AppError):
    code = "return_checks_required"
    message = (
        "A change-of-mind return must be unworn, with its tag, and with everything it came with."
    )


class ReturnNoteRequiredError(AppError):
    code = "return_note_required"
    message = "Tell us in a sentence or two what is different."


class ReturnNotWaitingError(ConflictError):
    code = "return_not_waiting"
    message = "This return isn't waiting for that step."


class SellerShippingNotReadyError(ConflictError):
    """Build E43: a seller's bag is listed from her home; buying waits for step 7."""

    code = "seller_shipping_not_ready"
    message = "This bag can't be bought online just yet. Save it and check back soon."


# ---------- Build E75: a seller's bag, sent by the seller ----------


class SellerPieceOnItsOwnError(AppError):
    code = "seller_piece_on_its_own"
    message = (
        "This piece comes straight from its seller, so it's paid for on its own. "
        "Keep only it in your bag to pay, then buy the rest separately."
    )


class NotYoursToSendError(NotFoundError):
    code = "not_found"
    message = "We couldn't find that sale."


class NothingToSendError(ConflictError):
    code = "nothing_to_send"
    message = "This sale doesn't need sending: it has already gone, or it was cancelled."


class CarrierInvalidError(AppError):
    code = "carrier_invalid"
    message = "Choose UPS, FedEx or USPS, or type the courier's name."


class TrackingNumberInvalidError(AppError):
    code = "tracking_number_invalid"
    message = "Type the tracking number the courier gave you (letters and numbers only)."
