from typing import Any, ClassVar

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core import context as allauth_context
from django.http import HttpRequest

from apps.users.accounts.managers import normalise_email


class AccountAdapter(DefaultAccountAdapter):  # type: ignore[misc]  # allauth has no type hints
    """Our changes to how django-allauth handles sign-up and login.

    allauth runs sign-up, login, email codes and password reset. This class is
    where we adjust its behaviour without copying its code.
    """

    # The words shoppers see. Build E15 made allauth's messages plain; build E26 uses
    # the Figma screens' own words (05 Sign in, 05 Sign up, 05 Forgot password, read
    # 1 Dec). The keys (and so the error codes) are allauth's and do not change, except
    # "no_account", ours (see ``authenticate``).
    error_messages: ClassVar[dict[str, str]] = {
        **DefaultAccountAdapter.error_messages,
        "account_inactive": "This account is switched off. Please contact us.",
        "cannot_remove_primary_email": "You can\u2019t remove your main email address.",
        "duplicate_email": "This email address is already on your account.",
        "email_password_mismatch": (
            "That email and password don\u2019t match. Try again, or reset your password."
        ),
        "email_taken": (
            "There\u2019s already a Samwab account with this email. "
            "Sign in with your password instead."
        ),
        "enter_current_password": "Please enter your current password.",
        "incorrect_code": (
            "That code doesn\u2019t match. Check the newest email, or send a new code."
        ),
        "incorrect_password": "That password isn\u2019t right. Please try again.",
        "invalid_or_expired_key": "That code has expired or was already used. Send a new code.",
        "invalid_login": "We couldn\u2019t sign you in. Check your details and try again.",
        "invalid_password_reset": (
            "That code has expired. Send a new one; the old code stops working."
        ),
        "no_account": (
            "There\u2019s no Samwab account for %s. "
            "Check the spelling, or create an account with this email."
        ),
        "too_many_login_attempts": "Too many tries. Wait a few minutes, then try again.",
        "unknown_email": "We couldn\u2019t find an account with that email address.",
        "unverified_primary_email": "Please verify your email first.",
        "rate_limited": "You\u2019re going a little fast. Wait a moment, then try again.",
        "same_as_current": "Please choose something different from your current one.",
    }

    def authenticate(self, request: HttpRequest, **credentials: Any) -> Any:
        """Sign in; when it fails because the email has no account, say so.

        Figma's "Sign in \u00b7 no account for this email" (the lead chose the screens'
        wording on 1 Dec, knowing it tells anyone whether an email is a member).
        allauth checks its failed-login limits first and counts this failure, so
        guessing emails is slowed down exactly like guessing passwords.
        """
        from django.core.exceptions import ValidationError

        from apps.users.accounts.models import User

        user = super().authenticate(request, **credentials)
        email = credentials.get("email")
        if user is None and email and not User.objects.filter(email__iexact=email).exists():
            message = self.error_messages["no_account"] % normalise_email(email)
            raise ValidationError({"email": ValidationError(message, code="no_account")})
        return user

    def send_confirmation_mail(
        self, request: HttpRequest, emailconfirmation: Any, signup: bool
    ) -> None:
        """Email our 6-digit code instead of allauth's link (build E26: email_codes).

        allauth calls this at sign-up and when she asks again through its email
        endpoint. A code refused by our limits (too soon, too many) is simply not sent.
        """
        from apps.platform.core.exceptions import AppError
        from apps.users.accounts import email_codes

        try:
            email_codes.send(emailconfirmation.email_address.user, request)
        except AppError:
            return

    def send_mail(self, template_prefix: str, email: str, context: dict[str, Any]) -> None:
        """Every account email gets the site's own address and our name (build E32a).

        Through the site's forwarding the API sees the Render address, and allauth's
        own templates printed it ("...an account on samwab-luxury-backnd.onrender.com").
        Our templates in ``templates/account/email/`` use only these values, in the
        frame every customer email shares (``apps/platform/core/emails.py``, E32b).
        """
        from apps.platform.core.emails import site_context

        context = {**site_context(), **context}
        if allauth_context.request is None:  # e.g. the admin or a job: allauth's needs one
            self.render_mail(template_prefix, email, {"email": email, **context}).send()
            return
        super().send_mail(template_prefix, email, context)

    def clean_email(self, email: str) -> str:
        """Store every email in lowercase, as the users table requires."""
        return normalise_email(super().clean_email(email))
