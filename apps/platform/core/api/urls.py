from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.platform.core.api.views import HealthView, JobsView, StatusView

app_name = "core"

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    # The website's status page (build E69): database and payments, checked once a minute.
    path("status/", StatusView.as_view(), name="status"),
    # Called every 30 minutes by the uptime monitor (build E30); not in the schema.
    path("jobs/run/<str:secret>/", JobsView.as_view(), name="jobs"),
    # The OpenAPI file the front end and Postman read, and a page to browse it.
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="core:schema"), name="docs"),
]
