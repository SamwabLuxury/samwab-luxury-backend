from django.urls import path

from apps.inventory.submissions.api import camera, views

app_name = "submissions"

urlpatterns = [
    # Build E71: the website calls this when a seller opens the sell flow.
    path("sell/wake/", views.WakeView.as_view(), name="wake"),
    path("sell/submissions/", views.SubmissionListView.as_view(), name="list"),
    path("sell/submissions/<str:id>/", views.SubmissionDetailView.as_view(), name="detail"),
    path("sell/submissions/<str:id>/shots/", views.ShotsView.as_view(), name="shots"),
    path("sell/submissions/<str:id>/photos/", views.PhotoUploadView.as_view(), name="photos"),
    path("sell/submissions/<str:id>/check/", views.CheckView.as_view(), name="check"),
    path(
        "sell/submissions/<str:id>/authentication/",
        views.AuthenticationView.as_view(),
        name="authentication",
    ),
    path(
        "sell/submissions/<str:id>/authenticate-now/",
        views.AuthenticateNowView.as_view(),
        name="authenticate-now",
    ),
    # Build E54: the live camera.
    path("sell/submissions/<str:id>/camera/", camera.CameraView.as_view(), name="camera"),
    path(
        "sell/submissions/<str:id>/camera/reconnect/",
        camera.CameraReconnectView.as_view(),
        name="camera_reconnect",
    ),
    path(
        "sell/submissions/<str:id>/camera/end/",
        camera.CameraEndView.as_view(),
        name="camera_end",
    ),
    path("sell/camera/", camera.PhoneView.as_view(), name="camera_phone"),
    path("sell/camera/pair/", camera.CameraPairView.as_view(), name="camera_pair"),
    path("sell/camera/photos/", camera.PhonePhotoView.as_view(), name="camera_photos"),
    path("sell/camera/checks/", camera.PhoneCheckView.as_view(), name="camera_checks"),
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
