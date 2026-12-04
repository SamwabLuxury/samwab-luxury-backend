from django.urls import path

from apps.users.mailing_list.api.views import (
    ConfirmView,
    JoinView,
    OneClickUnsubscribeView,
    UnsubscribeView,
)

app_name = "mailing_list"

urlpatterns = [
    path("mailing-list/", JoinView.as_view(), name="join"),
    path("mailing-list/confirm/", ConfirmView.as_view(), name="confirm"),
    path("mailing-list/unsubscribe/", UnsubscribeView.as_view(), name="unsubscribe"),
    # The List-Unsubscribe header's address (build E32b); not in the API schema.
    path(
        "mailing-list/one-click/<str:token>/", OneClickUnsubscribeView.as_view(), name="one_click"
    ),
]
