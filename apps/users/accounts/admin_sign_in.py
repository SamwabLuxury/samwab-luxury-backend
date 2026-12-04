"""The admin's sign-in pages in the Figma design (build E32c).

Figma "05 · Sign in" and "05 · Forgot password (reset with a code)", desktop and
mobile. Django's admin keeps its own login (``admin.site.login``, then our second
step); this module gives it:

- ``SignInForm``: the shop's wording, and a limit on wrong passwords (Django's admin
  has none): 5 wrong for one email locks that email out of the admin for 15 minutes.
- ``sign_in`` and ``sign_out``: the admin's own login and logout, answering 429 when
  locked, with the brand's context.
- Forgot password in three steps (``reset_email``, ``reset_code``, ``reset_new``), the
  same process as the main site: allauth's reset by code, so the same rate limits, the
  same 6-digit code that works for 10 minutes and the same designed email
  (``account/email/password_reset_code``, build E32b). At the end a staff member is
  signed in and goes on to the second step; anyone else is sent to the shop.

Every page is ``templates/admin/sign_in/``: a page of its own (not the admin's
frame), styled by ``samwab_admin/sign-in.css``; ``sign-in.js`` adds the code boxes,
the eye button, the password checks and the "new code" countdown, and every page works
without it.
"""

import hashlib
import time
from typing import Any, cast

from allauth.account import signals
from allauth.account.adapter import get_adapter
from allauth.account.forms import (
    ConfirmPasswordResetCodeForm,
    ResetPasswordForm,
    ResetPasswordKeyForm,
)
from allauth.account.internal.flows.password_reset_by_code import (
    PASSWORD_RESET_VERIFICATION_SESSION_KEY,
    PasswordResetVerificationProcess,
)
from allauth.account.models import EmailAddress
from allauth.core import ratelimit
from django import forms
from django.contrib import admin, messages
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import login
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from apps.users.accounts.models import User

# The shop's words (Figma "05 · Sign in" error state; the reset frames).
NO_MATCH = "That email and password don’t match. Try again, or reset your password."
NOT_STAFF = "This account can’t open the admin. Customers sign in on the shop, at {site}."
LOCKED = "Too many tries. Wait 15 minutes, or reset your password."
TOO_MANY_CODES = "Too many wrong codes. Send a new one."
EXPIRED = "That code has expired. Send a new one; the old code stops working."
TIMED_OUT = "That step has timed out. Please start again."
TOO_FAST = "You’re going a little fast. Wait a moment, then try again."
MISMATCH = "The two passwords don\u2019t match."
CHANGED = "Password changed. You’re signed in, and other devices were signed out."

LOCK_AFTER = 5  # wrong passwords for one email...
LOCK_SECONDS = 15 * 60  # ...within this long lock it for this long
RESEND_AFTER = 60  # seconds before "Send a new code" works

_SESSION = PASSWORD_RESET_VERIFICATION_SESSION_KEY  # allauth's reset, as on the main site
_EMAIL = "admin_reset_email"  # the email typed in step 1, for "expired" and "send again"
_NOTICE = "admin_reset_notice"  # a line to show on step 1 after starting again
_MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"


# ---------- the wrong-password limit ----------


def _normalise(email: str) -> str:
    return email.strip().lower()


def _lock_key(email: str) -> str:
    digest = hashlib.sha256(_normalise(email).encode()).hexdigest()
    return f"admin-sign-in:wrong:{digest}"


def is_locked(email: str) -> bool:
    return int(cache.get(_lock_key(email), 0)) >= LOCK_AFTER


def count_wrong_password(email: str) -> None:
    key = _lock_key(email)
    if cache.add(key, 1, LOCK_SECONDS):
        return
    try:
        cache.incr(key)
    except ValueError:  # expired between the two calls
        cache.set(key, 1, LOCK_SECONDS)


def clear_wrong_passwords(email: str) -> None:
    cache.delete(_lock_key(email))


class SignInForm(AdminAuthenticationForm):
    """The admin's login form with the shop's words and the wrong-password limit."""

    error_messages: dict[str, Any] = {  # noqa: RUF012 (Django reads it from the class)
        **AdminAuthenticationForm.error_messages,
        "invalid_login": NO_MATCH,
        "inactive": NO_MATCH,
    }

    locked = False

    def __init__(self, request: HttpRequest | None = None, *args: Any, **kwargs: Any) -> None:
        super().__init__(request, *args, **kwargs)
        self.fields["username"].widget.attrs.update(
            {"autocomplete": "username", "inputmode": "email", "autofocus": True}
        )
        self.fields["password"].widget.attrs.update({"autocomplete": "current-password"})

    def clean(self) -> dict[str, Any]:
        email = _normalise(self.cleaned_data.get("username") or "")
        if email:
            self.cleaned_data["username"] = email
        if email and is_locked(email):
            self.locked = True
            raise ValidationError(LOCKED, code="locked")
        try:
            cleaned = super().clean()
        except ValidationError as error:
            if email and error.code == "invalid_login":
                count_wrong_password(email)
            raise
        clear_wrong_passwords(email)
        return cleaned

    def confirm_login_allowed(self, user: Any) -> None:
        super(AdminAuthenticationForm, self).confirm_login_allowed(user)  # active?
        if not user.is_staff:
            site = brand()["site_name"]
            raise ValidationError(NOT_STAFF.format(site=site), code="not_staff")


def brand() -> dict[str, str]:
    """The company and the shop's address, for the pages' footer and links."""
    from apps.platform.core.emails import site_context

    context = site_context()
    return {
        "company": context["company"],
        "site_url": context["site_url"],
        "site_name": context["site_name"],
    }


def _context(**extra: Any) -> dict[str, Any]:
    return {"brand": brand(), **extra}


@sensitive_post_parameters()
@never_cache
def sign_in(request: HttpRequest) -> HttpResponse:
    """The admin's own login (same form, template and redirects), answering 429 when locked."""
    response = admin.site.login(request, extra_context=_context())
    form = getattr(response, "context_data", {}).get("form")
    if getattr(form, "locked", False):
        response.status_code = 429
    return response


@never_cache
def sign_out(request: HttpRequest) -> HttpResponse:
    return admin.site.logout(request, extra_context=_context())


class NewPasswordForm(ResetPasswordKeyForm):  # type: ignore[misc]  # allauth has no types
    """allauth's new-password form (its password rules), with the shop's words when the
    two passwords differ (allauth's "You must type the same password each time" is
    written into its form, not the adapter)."""

    def clean(self) -> dict[str, Any]:
        cleaned = forms.Form.clean(self) or {}  # skips allauth's own match check
        first, second = cleaned.get("password1"), cleaned.get("password2")
        if first and second and first != second:
            self.add_error("password2", MISMATCH)
        return cleaned


# ---------- forgot password, 1 of 3: the email ----------


@never_cache
def reset_email(request: HttpRequest) -> HttpResponse:
    form = ResetPasswordForm(request.POST or None, initial={"email": request.GET.get("email", "")})
    form.fields["email"].widget.attrs.update(
        {"autocomplete": "email", "inputmode": "email", "autofocus": True}
    )
    status = 200
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        if ratelimit.consume(request, action="reset_password", key=email.lower()):
            form.save(request)
            request.session[_EMAIL] = email
            return HttpResponseRedirect(reverse("admin_reset:code"))
        form.add_error(None, TOO_FAST)
        status = 429
    notice = request.session.pop(_NOTICE, "")
    context = _context(form=form, notice=notice, step=1)
    return render(request, "admin/sign_in/reset_email.html", context, status=status)


# ---------- 2 of 3: the code ----------


@never_cache
def reset_code(request: HttpRequest) -> HttpResponse:
    email = request.session.get(_EMAIL, "")
    process = PasswordResetVerificationProcess.resume(request)
    if not email:
        return HttpResponseRedirect(reverse("admin_reset:email"))
    if process and process.state.get("code_confirmed"):
        return HttpResponseRedirect(reverse("admin_reset:new"))
    if request.method == "POST" and request.POST.get("resend"):
        return _send_again(request, email, process)
    if not process:  # the 10 minutes ran out
        return _code_page(request, email, None, expired=True)
    form = ConfirmPasswordResetCodeForm(request.POST or None, code=process.code)
    form.fields["code"].widget.attrs.update(
        {"autocomplete": "one-time-code", "inputmode": "numeric", "maxlength": 6}
    )
    if request.method == "POST":
        if form.is_valid():
            process.confirm_code()
            return HttpResponseRedirect(reverse("admin_reset:new"))
        if not process.record_invalid_attempt():  # the last try: start again
            request.session.pop(_EMAIL, None)
            request.session[_NOTICE] = TOO_MANY_CODES
            return HttpResponseRedirect(reverse("admin_reset:email"))
    return _code_page(request, email, process, form=form)


def _send_again(
    request: HttpRequest, email: str, process: PasswordResetVerificationProcess | None
) -> HttpResponse:
    if process and _wait_left(process):
        return _code_page(request, email, process)
    if not ratelimit.consume(request, action="reset_password", key=email.lower()):
        return _code_page(request, email, process, problem=TOO_FAST, status=429)
    form = ResetPasswordForm({"email": email})
    if form.is_valid():  # it was valid in step 1
        form.save(request)  # a new code; the old one stops working
    return HttpResponseRedirect(reverse("admin_reset:code"))


def _wait_left(process: PasswordResetVerificationProcess | None) -> int:
    if not process:
        return 0
    return max(0, int(RESEND_AFTER - (time.time() - process.state["at"])))


def _code_page(
    request: HttpRequest,
    email: str,
    process: PasswordResetVerificationProcess | None,
    *,
    form: forms.Form | None = None,
    expired: bool = False,
    problem: str = "",
    status: int = 200,
) -> HttpResponse:
    if form is None:
        form = ConfirmPasswordResetCodeForm(code="")
        form.fields["code"].widget.attrs.update(
            {"autocomplete": "one-time-code", "inputmode": "numeric", "maxlength": 6}
        )
    context = _context(
        form=form,
        email=email,
        expired=expired,
        problem=EXPIRED if expired else problem,
        wait=_wait_left(process),
        step=2,
    )
    return render(request, "admin/sign_in/reset_code.html", context, status=status)


# ---------- 3 of 3: the new password ----------


@sensitive_post_parameters()
@never_cache
def reset_new(request: HttpRequest) -> HttpResponse:
    process = PasswordResetVerificationProcess.resume(request)
    if not process:
        if request.session.pop(_EMAIL, None):
            request.session[_NOTICE] = TIMED_OUT
        return HttpResponseRedirect(reverse("admin_reset:email"))
    if not process.state.get("code_confirmed"):
        return HttpResponseRedirect(reverse("admin_reset:code"))
    user = cast(User, process.user)
    form = NewPasswordForm(request.POST or None, user=user)
    for name in ("password1", "password2"):
        form.fields[name].widget.attrs.update({"autocomplete": "new-password"})
    if request.method == "POST" and form.is_valid():
        form.save()
        return _finish(request, user)
    context = _context(form=form, email=process.state["email"], step=3)
    return render(request, "admin/sign_in/reset_new.html", context)


def _finish(request: HttpRequest, user: User) -> HttpResponse:
    """What allauth does at the end of a reset, then the admin's own sign-in.

    Not allauth's ``finish()``: it signs in through allauth's own pages, which this
    API-only project does not serve. Changing the password signs out every other
    device: Django checks a hash of the password on each request.
    """
    request.session.pop(_SESSION, None)
    request.session.pop(_EMAIL, None)
    signals.password_reset.send(sender=User, request=request, user=user)
    adapter = get_adapter(request)
    forget = getattr(adapter, "_delete_login_attempts_cached_email", None)
    for address in EmailAddress.objects.filter(user=user).values_list("email", flat=True):
        clear_wrong_passwords(address)
        if forget:  # the main site's wrong-password count, as allauth clears it
            forget(request, email=address)
    clear_wrong_passwords(user.email)
    if user.is_active and user.is_staff:
        login(request, user, backend=_MODEL_BACKEND)
        messages.success(request, CHANGED)
        return HttpResponseRedirect(reverse("admin:index"))  # then the second step
    context = _context(step=4)
    return render(request, "admin/sign_in/reset_done.html", context)
