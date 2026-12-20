from apps.platform.core.exceptions import AppError


class PaymentProviderError(AppError):
    """The payment provider refused or could not be reached. HTTP 502.

    The provider's own message is logged, never shown: it can name keys or accounts.
    """

    status_code = 502
    code = "payment_provider_error"
    message = (
        "We couldn't reach our payment provider, so nothing was charged. "
        "Please try again in a moment."
    )


class WebhookSignatureError(AppError):
    """A webhook failed the provider's signature check. HTTP 400."""

    status_code = 400
    code = "webhook_signature_invalid"
    message = "The webhook signature could not be verified."


class TaxAddressError(AppError):
    """Stripe Tax could not place the delivery address (``customer_tax_location_invalid``),
    or there is no address to work tax out from. HTTP 422 (build E22)."""

    code = "tax_address_invalid"
    message = (
        "We couldn't work out sales tax for this address, so nothing was charged. "
        "Please check the state and the ZIP or postal code, then try again."
    )


class PayoutsNotSetUpError(AppError):
    """Listing needs her payout account and card on file first (S13, build E58). HTTP 409."""

    status_code = 409
    code = "payouts_not_set_up"
    message = (
        "Set up payouts to list it: we need to know where to send your money, and a card "
        "for the failed-sale fee. Your earlier steps are saved."
    )


class CardSetupNotFoundError(AppError):
    """The card setup she names is not the one we started for her (build E58). HTTP 404."""

    status_code = 404
    code = "not_found"
    message = "We couldn't find that card. Please add it again."


class IdentityNotVerifiedError(AppError):
    """Listing needs her ID confirmed first, when required (build E59). HTTP 409."""

    status_code = 409
    code = "identity_not_verified"
    message = "Confirm it's you to list it: a photo of your ID and a selfie, on Stripe's page."


class IdentityAlreadyVerifiedError(AppError):
    """Her ID is already confirmed: nothing to start (build E59). HTTP 409."""

    status_code = 409
    code = "identity_already_verified"
    message = "Your ID is already confirmed."
