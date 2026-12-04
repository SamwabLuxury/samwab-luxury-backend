"""The admin's gate: no admin page for a staff member until she passes the second step.

Django's admin has its own login page, which skips allauth and so skips two-step
login (allauth docs, "Admin"). allauth's own fix sends people to its login page,
which this API-only project does not serve, so the admin gets its own second step
(``two_step_views``) and this middleware sends staff there.
"""

from collections.abc import Callable
from urllib.parse import quote

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse

from apps.users.accounts import selectors, two_step


class AdminTwoStepMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        page = self._second_step_page(request)
        if page:
            next_page = quote(request.get_full_path(), safe="/")
            return HttpResponseRedirect(f"{reverse(page)}?next={next_page}")
        return self.get_response(request)

    @staticmethod
    def _second_step_page(request: HttpRequest) -> str | None:
        """The second-step page this request must go to first, or None to let it through."""
        user = request.user
        if not (user.is_authenticated and user.is_active and user.is_staff):
            return None  # the admin itself answers everyone else
        path = request.path_info
        if not path.startswith(reverse("admin:index")):
            return None  # only the admin; the API has allauth's own second step
        if path in (reverse("admin:login"), reverse("admin:logout")):
            return None
        if path.startswith(reverse("two_step:verify")):
            return None  # the second-step pages themselves
        if path.startswith(reverse("admin_reset:email")):
            return None  # forgot password (build E32c)
        # Checked on every admin page, so a reset (lost phone) takes effect at once.
        if not selectors.has_two_step_login(user):
            return "two_step:setup"
        if not two_step.has_passed(request):
            return "two_step:verify"
        return None


# allauth answers some sign-in steps with only a status and no words: 409 when the
# password reset code she typed has run out (or another step has timed out) and 429
# when she is going too fast. The screens need words (build E26), so these get the
# Figma wording in allauth's own error shape: {"status", "errors": [{"code",
# "message"}]}. (Email codes are ours and have their words: email_codes.py.)
_EXPIRED_RESET = "That code has expired. Send a new one; the old code stops working."
_TIMED_OUT = "That step has timed out. Please start again."
_TOO_FAST = "You’re going a little fast. Wait a moment, then try again."


def _words_for(path: str, status: int) -> tuple[str, str]:
    if status == 429:
        return "rate_limited", _TOO_FAST
    if path.endswith("/auth/password/reset"):
        return "code_expired", _EXPIRED_RESET
    return "flow_expired", _TIMED_OUT


class AuthWordsMiddleware:
    """Adds plain words to allauth's wordless 409 and 429 answers."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        import json

        response = self.get_response(request)
        if not request.path.startswith("/_allauth/") or response.status_code not in (409, 429):
            return response
        try:
            body = json.loads(response.content)
        except ValueError:
            return response
        if not isinstance(body, dict) or "errors" in body:
            return response
        code, message = _words_for(request.path, response.status_code)
        body["errors"] = [{"code": code, "message": message}]
        response.content = json.dumps(body).encode()
        return response
