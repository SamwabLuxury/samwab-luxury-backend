"""Forgot password for the admin (build E32c), mounted at /admin/reset-password/ before
the admin itself. Three steps, as in Figma: the email, the code, the new password."""

from django.urls import path

from apps.users.accounts import admin_sign_in

app_name = "admin_reset"

urlpatterns = [
    path("", admin_sign_in.reset_email, name="email"),
    path("code/", admin_sign_in.reset_code, name="code"),
    path("new/", admin_sign_in.reset_new, name="new"),
]
