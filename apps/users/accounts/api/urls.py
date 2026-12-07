from django.urls import path

from apps.users.accounts.api.views import (
    ActivityView,
    EmailChangeConfirmView,
    EmailChangeView,
    MeView,
    SendEmailCodeView,
    VerifyEmailCodeView,
)

app_name = "accounts"

urlpatterns = [
    path("me/", MeView.as_view(), name="me"),
    path("me/email/send-code/", SendEmailCodeView.as_view(), name="email-send-code"),
    path("me/email/verify/", VerifyEmailCodeView.as_view(), name="email-verify"),
    path("me/email/change/", EmailChangeView.as_view(), name="email-change"),
    path("me/email/change/confirm/", EmailChangeConfirmView.as_view(), name="email-change-confirm"),
    path("me/activity/", ActivityView.as_view(), name="activity"),
]
