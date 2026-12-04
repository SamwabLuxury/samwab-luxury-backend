"""Site-wide admin wording (build E16). Django's default home heading is
"Site administration"; staff see "Home". The look and menu are in settings (UNFOLD).

Sign-in, sign-out and forgot password are pages of their own in the Figma design
(build E32c, ``apps/users/accounts/admin_sign_in.py``)."""

from django.contrib import admin

from apps.users.accounts.admin_sign_in import SignInForm

admin.site.index_title = "Home"
admin.site.site_title = "Samwab admin"
admin.site.site_header = "Samwab"
admin.site.login_template = "admin/sign_in/sign_in.html"
admin.site.logout_template = "admin/sign_in/signed_out.html"
admin.site.login_form = SignInForm
