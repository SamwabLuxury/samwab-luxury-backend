"""Errors for signing up and verifying an email (build E26), in the Figma screens' words."""

from apps.platform.core.exceptions import AppError, ConflictError


class IncorrectCodeError(AppError):
    code = "incorrect_code"
    message = "That code doesn’t match. Check the newest email, or send a new code."


class CodeExpiredError(AppError):
    """Too old, tried 3 times, replaced by a newer code, or none was sent."""

    code = "code_expired"
    message = "That code has expired or was already used. Send a new code."


class CodeTooSoonError(AppError):
    status_code = 429
    code = "code_too_soon"
    message = "Wait a moment, then send a new code."

    def __init__(self, seconds: int | None = None) -> None:
        super().__init__(f"Wait {seconds} seconds, then send a new code." if seconds else None)


class TooManyCodesError(AppError):
    status_code = 429
    code = "too_many_codes"
    message = "That’s a lot of codes. Wait an hour, then send a new one."


class EmailAlreadyVerifiedError(ConflictError):
    code = "email_already_verified"
    message = "Your email is already verified."


class SameEmailError(AppError):
    """Changing her email to the one she already has (build E35)."""

    code = "same_email"
    message = "That’s already your email address."


class EmailTakenError(ConflictError):
    """Another account already uses the new address (build E35)."""

    code = "email_taken"
    message = "There’s already a Samwab account with this email. Use a different one."
