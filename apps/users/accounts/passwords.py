"""The password rules on the Figma screens (05 Sign up, 05 Forgot password; build E26).

"At least 8 characters", "A letter and a number", "Not the same as your email",
plus Django's list of passwords too easy to guess. Django's own checks, with the
screens' words; the error codes stay Django's, and the new rule has its own.
"""

from typing import Any

from django.contrib.auth import password_validation as django_rules
from django.core.exceptions import ValidationError


class AtLeastEightCharacters(django_rules.MinimumLengthValidator):
    def __init__(self) -> None:
        super().__init__(min_length=8)

    def get_error_message(self) -> str:
        return "Use at least 8 characters."

    def get_help_text(self) -> str:
        return "At least 8 characters"


class ALetterAndANumber:
    def validate(self, password: str, user: Any = None) -> None:
        if not (any(c.isalpha() for c in password) and any(c.isdigit() for c in password)):
            raise ValidationError(
                "Use a letter and a number.", code="password_needs_letter_and_number"
            )

    def get_help_text(self) -> str:
        return "A letter and a number"


class NotLikeYourEmail(django_rules.UserAttributeSimilarityValidator):
    def get_error_message(self) -> str:
        return "Choose a password that isn’t like your email."

    def get_help_text(self) -> str:
        return "Not the same as your email"


class NotTooEasyToGuess(django_rules.CommonPasswordValidator):
    def get_error_message(self) -> str:
        return "That password is too easy to guess. Try another."

    def get_help_text(self) -> str:
        return "Not one of the passwords people guess first"
