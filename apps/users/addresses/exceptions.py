from apps.platform.core.exceptions import AppError


class AddressLimitError(AppError):
    """HTTP 422."""

    code = "address_limit_reached"
    message = "You can keep up to 20 addresses. Please remove one to add another."


class DefaultAddressNeededError(AppError):
    """HTTP 422 (build E33)."""

    code = "default_address_needed"
    message = "Choose another address as your default first; then this one stops being it."
