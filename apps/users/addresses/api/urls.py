from django.urls import path

from apps.users.addresses.api.views import AddressDetailView, AddressListView

app_name = "addresses"

urlpatterns = [
    path("me/addresses/", AddressListView.as_view(), name="list"),
    path("me/addresses/<uuid:pk>/", AddressDetailView.as_view(), name="detail"),
]
