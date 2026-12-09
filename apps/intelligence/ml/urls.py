from django.urls import path

from apps.intelligence.ml.api.reference import ReferencePhotosView
from apps.intelligence.ml.api.views import MlWebhookView

app_name = "ml"

urlpatterns = [
    path("webhooks/ml/", MlWebhookView.as_view(), name="webhook"),
    # Build E40: the reference set the photo service builds its index from.
    path("internal/ml/reference-photos/", ReferencePhotosView.as_view(), name="reference"),
]
