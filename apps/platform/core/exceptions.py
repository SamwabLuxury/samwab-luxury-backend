"""Errors that services raise when a business rule says no.

Services know nothing about HTTP. They raise one of these, and the API layer
(``apps/platform/core/api/errors.py``) turns it into the right response.

Each app adds its own errors by extending these, for example::

    class BidTooLow(AppError):
        code = "bid_too_low"
        message = "Your bid is below the lowest amount allowed."
"""

from typing import Any


class AppError(Exception):
    """A request we understood but a business rule says no. Becomes HTTP 422."""

    status_code = 422
    code = "error"
    message = "Something went wrong. Please try again."
    # Optional: one entry per thing that is wrong, in the ``errors`` list of the
    # response (``{"field", "code", "message"}``), such as each missing photo (E38).
    errors: list[dict[str, Any]] | None = None

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        if message is not None:
            self.message = message
        if code is not None:
            self.code = code
        if errors is not None:
            self.errors = errors
        super().__init__(self.message)


class NotFoundError(AppError):
    """The thing asked for does not exist, or this user may not know it exists."""

    status_code = 404
    code = "not_found"
    message = "We couldn't find what you were looking for."


class PermissionDeniedError(AppError):
    """The user is logged in but is not allowed to do this."""

    status_code = 403
    code = "permission_denied"
    message = "Sorry, you don't have access to this."


class ConflictError(AppError):
    """The request clashes with the current state, for example a piece already sold."""

    status_code = 409
    code = "conflict"
    message = "This can't be done right now. Please refresh the page and try again."
