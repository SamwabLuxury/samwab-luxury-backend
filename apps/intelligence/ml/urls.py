from django.urls import path

from apps.intelligence.ml.api.views import MlWebhookView

app_name = "ml"

urlpatterns = [
    path("webhooks/ml/", MlWebhookView.as_view(), name="webhook"),
]
