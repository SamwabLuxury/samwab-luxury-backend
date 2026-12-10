from django.urls import path

from apps.inventory.submissions.api import views

app_name = "submissions"

urlpatterns = [
    path("sell/submissions/", views.SubmissionListView.as_view(), name="list"),
    path("sell/submissions/<str:id>/", views.SubmissionDetailView.as_view(), name="detail"),
    path("sell/submissions/<str:id>/shots/", views.ShotsView.as_view(), name="shots"),
    path("sell/submissions/<str:id>/photos/", views.PhotoUploadView.as_view(), name="photos"),
    path("sell/submissions/<str:id>/check/", views.CheckView.as_view(), name="check"),
    path("sell/submissions/<str:id>/status/", views.StatusView.as_view(), name="status"),
    path(
        "sell/submissions/<str:id>/identification/",
        views.IdentificationView.as_view(),
        name="identification",
    ),
    path(
        "sell/submissions/<str:id>/payout-preview/",
        views.PayoutPreviewView.as_view(),
        name="payout_preview",
    ),
    path("sell/submissions/<str:id>/list/", views.ListView.as_view(), name="list"),
    path("sell/agreement-points/", views.AgreementPointsView.as_view(), name="agreement_points"),
]
