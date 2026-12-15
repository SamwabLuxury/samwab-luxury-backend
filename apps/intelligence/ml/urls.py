from django.urls import path

from apps.intelligence.ml.api.candidates import ComparableCandidatesView
from apps.intelligence.ml.api.reference import ReferencePhotosView
from apps.intelligence.ml.api.views import MlWebhookView

app_name = "ml"

urlpatterns = [
    path("webhooks/ml/", MlWebhookView.as_view(), name="webhook"),
    # Build E40: the reference set the photo service builds its index from.
    path("internal/ml/reference-photos/", ReferencePhotosView.as_view(), name="reference"),
    # Build E52: the weekly price job's sales, for staff to approve as past sales.
    path(
        "internal/comparable-candidates/",
        ComparableCandidatesView.as_view(),
        name="comparable_candidates",
    ),
]
