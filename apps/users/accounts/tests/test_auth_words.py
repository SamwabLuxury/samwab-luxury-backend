"""Words for allauth's wordless 409 and 429 answers (build E26): the edge cases.

The everyday cases (an expired code, a new code too soon) run through the real
API in test_signup.py; these check what the middleware must leave alone.
"""

import json

from django.http import HttpResponse, JsonResponse
from django.test import RequestFactory

from apps.users.accounts.middleware import AuthWordsMiddleware


def answer(path: str, response: HttpResponse) -> HttpResponse:
    return AuthWordsMiddleware(lambda request: response)(RequestFactory().post(path))


def test_an_answer_that_is_not_json_is_left_alone() -> None:
    response = answer("/_allauth/browser/v1/auth/login", HttpResponse("busy", status=429))

    assert response.content == b"busy"


def test_an_answer_that_already_has_words_is_left_alone() -> None:
    body = {"status": 409, "errors": [{"code": "x", "message": "Already said."}]}

    response = answer("/_allauth/browser/v1/auth/login", JsonResponse(body, status=409))

    assert json.loads(response.content) == body


def test_answers_outside_allauth_are_left_alone() -> None:
    response = answer("/api/v1/orders/", JsonResponse({"status": 409}, status=409))

    assert json.loads(response.content) == {"status": 409}


def test_another_step_that_timed_out_says_start_again() -> None:
    response = answer(
        "/_allauth/browser/v1/auth/2fa/authenticate", JsonResponse({"status": 409}, status=409)
    )

    assert json.loads(response.content)["errors"] == [
        {"code": "flow_expired", "message": "That step has timed out. Please start again."}
    ]
