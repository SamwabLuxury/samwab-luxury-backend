"""Offer errors. The wording never hints at the seller's lowest price (Part B, B2)."""

from apps.platform.core.exceptions import AppError, ConflictError, NotFoundError


class OffersNotOpenError(ConflictError):
    code = "offers_not_open"
    message = "This piece doesn't take offers."


class ListingReservedError(ConflictError):
    code = "listing_reserved"
    message = "Someone's offer on this piece was accepted. It may come back if they don't pay."


class OfferTooLowError(AppError):
    code = "offer_too_low"
    message = "Offers must be at least half the asking price."


class OfferAboveAskError(AppError):
    code = "offer_above_ask"
    message = "That's at or above the asking price: you can buy it now instead."


class OfferAlreadyOpenError(ConflictError):
    code = "offer_already_open"
    message = "You already have an offer waiting for an answer on this piece."


class TooManyOffersError(ConflictError):
    code = "too_many_offers"
    message = "You've made 3 offers on this piece in the last 24 hours. Try again later."


class OfferClosedError(ConflictError):
    code = "offer_closed"
    message = "This offer has already been answered, withdrawn or has expired."


class NotYourTurnError(ConflictError):
    code = "not_your_turn"
    message = "This offer is waiting for the other person's answer."


class CounterBelowLowestError(AppError):
    code = "counter_below_lowest_price"
    message = "That's below the lowest price you set. Lower it first if you'd like to."


class LowestAboveAskError(AppError):
    code = "lowest_above_ask"
    message = "Your lowest price can't be above your asking price."


class ConversationNotFoundError(NotFoundError):
    code = "not_found"
