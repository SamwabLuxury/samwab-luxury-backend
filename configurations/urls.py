"""Main URL list. Each app keeps its own URLs and is mounted here."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import URLPattern, URLResolver, include, path

from apps.users.accounts import admin_sign_in

urlpatterns: list[URLPattern | URLResolver] = [
    # The admin's second step (two-step login), before the admin so it is found first.
    path("admin/two-step/", include("apps.users.accounts.two_step_urls")),
    # The admin's sign-in and sign-out in the Figma design, and forgot password (E32c).
    path("admin/login/", admin_sign_in.sign_in, name="admin_sign_in"),
    path("admin/logout/", admin_sign_in.sign_out, name="admin_sign_out"),
    path("admin/reset-password/", include("apps.users.accounts.admin_sign_in_urls")),
    path("admin/", admin.site.urls),
    path("api/v1/", include("apps.platform.core.api.urls")),
    path("api/v1/", include("apps.users.accounts.api.urls")),
    path("api/v1/", include("apps.inventory.catalog.api.urls")),
    path("api/v1/", include("apps.inventory.passports.api.urls")),
    path("api/v1/", include("apps.shop.listings.api.urls")),
    path("api/v1/", include("apps.users.addresses.api.urls")),
    path("api/v1/", include("apps.users.mailing_list.api.urls")),
    path("api/v1/", include("apps.users.legal.api.urls")),
    path("api/v1/", include("apps.shop.orders.api.urls")),
    path("api/v1/", include("apps.inventory.submissions.api.urls")),
    path("api/v1/", include("apps.shop.offers.api.urls")),
    path("", include("apps.money.payments.urls")),
    path("", include("apps.intelligence.ml.urls")),
    # Sign-up, login, email codes and password reset (django-allauth, headless).
    path("_allauth/", include("allauth.headless.urls")),
]

# On your machine (DEBUG on), Django serves uploaded photos itself. The live site
# serves them from the storage (a cloud bucket), never through Django.
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Used when DEBUG is off: API paths answer in JSON, everything else as a normal page.
handler404 = "apps.platform.core.api.errors.page_not_found"
handler500 = "apps.platform.core.api.errors.server_error"
